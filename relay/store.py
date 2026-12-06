"""What the relay keeps in Postgres (the knowledge-base database): badges, conversations and the questions asked.

Badges register themselves; their secret is never stored: it is HMAC(TIA_MASTER_KEY, "<id>:<gen>"), so bumping a
badge's gen (or blocking it) revokes it. Conversation rows give usage (minutes per badge and for the whole service);
question rows give the internal statistics (relay/stats.py)."""
import hashlib, hmac, os, threading
import psycopg

SCHEMA = [
    """create table if not exists devices (id text primary key, uuid text, mac text, fw text, ip text,
       gen int not null default 0, blocked boolean not null default false,
       created timestamptz not null default now(), registered timestamptz not null default now(),
       last_seen timestamptz not null default now())""",
    """create table if not exists conversations (id bigserial primary key, device text not null, lang text,
       started timestamptz not null default now(), beat timestamptz not null default now(), ended timestamptz)""",
    "create index if not exists conversations_device on conversations (device, started)",
    """create table if not exists questions (id bigserial primary key, device text not null, lang text, source text,
       text text, query text, at timestamptz not null default now())""",
]

def secret(device, gen):
    return hmac.new(bytes.fromhex(os.environ["TIA_MASTER_KEY"]), f"{device}:{gen}".encode(), hashlib.sha256).hexdigest()

class Store:
    def __init__(self, url):
        self.url, self.db, self.lock = url, None, threading.Lock()

    def q(self, sql, args=(), one=False):
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.db is None or self.db.closed:
                        self.db = psycopg.connect(self.url, autocommit=True)
                        for s in SCHEMA: self.db.execute(s)
                    cur = self.db.execute(sql, args)
                    rows = cur.fetchall() if cur.description else []
                    return (rows[0] if rows else None) if one else rows
                except psycopg.OperationalError:
                    self.db = None
                    if attempt: raise

    # badges
    def device(self, id):
        return self.q("select gen, blocked from devices where id = %s", (id,), one=True)

    def register(self, id, uuid, mac, fw, ip):
        """Create or re-register a badge (a re-registration issues a new secret). Returns its secret."""
        row = self.q("""insert into devices (id, uuid, mac, fw, ip) values (%s, %s, %s, %s, %s)
                        on conflict (id) do update set gen = devices.gen + 1, fw = excluded.fw, ip = excluded.ip, registered = now()
                        returning gen, blocked""", (id, uuid, mac, fw, ip), one=True)
        return None if row[1] else secret(id, row[0])

    def registrations_from(self, ip):
        return self.q("select count(*) from devices where ip = %s and registered > now() - interval '1 hour'", (ip,), one=True)[0]

    def seen(self, id):
        self.q("update devices set last_seen = now() where id = %s", (id,))

    # usage
    USED = "coalesce(sum(extract(epoch from (coalesce(ended, beat) - started))), 0)"

    def usage(self, device):
        """(this badge's seconds today, all badges' seconds today)."""
        mine = self.q(f"select {self.USED} from conversations where device = %s and started >= date_trunc('day', now())", (device,), one=True)[0]
        total = self.q(f"select {self.USED} from conversations where started >= date_trunc('day', now())", one=True)[0]
        return float(mine), float(total)

    def start(self, device, lang):
        """A new conversation for this badge; it ends any other one the badge still has (one at a time: a badge that
        reconnects takes over, and a copied secret can't run conversations in parallel)."""
        self.q("update conversations set ended = now() where device = %s and ended is null", (device,))
        return self.q("insert into conversations (device, lang) values (%s, %s) returning id", (device, lang), one=True)[0]

    def beat(self, conv):
        """Returns False if the conversation was ended elsewhere (the badge started another one)."""
        return bool(self.q("update conversations set beat = now() where id = %s and ended is null returning id", (conv,)))

    def end(self, conv):
        self.q("update conversations set ended = now() where id = %s and ended is null", (conv,))

    # statistics
    def question(self, device, lang, source, text, query):
        self.q("insert into questions (device, lang, source, text, query) values (%s, %s, %s, %s, %s)",
               (device, lang, source, text[:500], (query or "")[:200]))
