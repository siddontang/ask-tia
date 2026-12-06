"""What the relay keeps in Postgres (the knowledge-base database): badges, conversations and the questions asked.

Badges register themselves once. Their secret is never stored: it is HMAC(TIA_MASTER_KEY, "<id>:<gen>"). A badge
that is already registered cannot register again, since that would hand its identity to whoever asks, until an
operator resets it with relay/admin.py; a reset also revokes its old secret. A blocked badge is refused. An unlimited
badge (the operator's own) skips the daily limits; its time still counts toward the service total.

Each conversation reserves its time budget when it starts, in one transaction that also ends the badge's previous
conversation, so the daily limits hold when many badges start at once and a badge never has two conversations.
A finished conversation counts the time it ran. One whose relay went away counts up to its last heartbeat.
Question rows give the internal statistics (relay/stats.py)."""
import hashlib, hmac, os, threading
import psycopg

STALE = "interval '1 minute'"   # an open conversation with no heartbeat for this long has lost its relay
SCHEMA = [
    """create table if not exists devices (id text primary key, uuid text, mac text, fw text, ip text,
       gen int not null default 0, blocked boolean not null default false,
       created timestamptz not null default now(), registered timestamptz not null default now(),
       last_seen timestamptz not null default now())""",
    "alter table devices add column if not exists reset boolean not null default false",
    "alter table devices add column if not exists unlimited boolean not null default false",
    """create table if not exists conversations (id bigserial primary key, device text not null, lang text,
       started timestamptz not null default now(), beat timestamptz not null default now(), ended timestamptz)""",
    "alter table conversations add column if not exists budget int not null default 0",
    "create index if not exists conversations_device on conversations (device, started)",
    f"update conversations set ended = beat where ended is null and beat < now() - {STALE}",
    """update conversations c set ended = now() where ended is null
       and exists (select 1 from conversations d where d.device = c.device and d.ended is null and d.id > c.id)""",
    "create unique index if not exists conversations_one_open on conversations (device) where ended is null",
    """create table if not exists questions (id bigserial primary key, device text not null, lang text, source text,
       text text, query text, at timestamptz not null default now())""",
]
# Seconds a conversation counts today: an open one its whole reservation, a finished one the time it ran.
USED = "coalesce(sum(case when ended is null then greatest(budget, extract(epoch from beat - started)) " \
       "else extract(epoch from ended - started) end), 0)"
TODAY = "started >= date_trunc('day', now())"

def secret(device, gen):
    return hmac.new(bytes.fromhex(os.environ["TIA_MASTER_KEY"]), f"{device}:{gen}".encode(), hashlib.sha256).hexdigest()

class Store:
    def __init__(self, url):
        self.url, self.db, self.lock = url, None, threading.Lock()

    def run(self, fn):
        """fn(connection) in one transaction. Reconnects (and checks the schema) once if the connection dropped."""
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.db is None or self.db.closed:
                        self.db = psycopg.connect(self.url, autocommit=True)
                        with self.db.transaction():
                            self.db.execute("select pg_advisory_xact_lock(hashtext('ask-tia schema'))")
                            for s in SCHEMA: self.db.execute(s)
                    with self.db.transaction():
                        return fn(self.db)
                except psycopg.OperationalError:
                    self.db = None
                    if attempt: raise

    def q(self, sql, args=(), one=False):
        def go(db):
            cur = db.execute(sql, args)
            rows = cur.fetchall() if cur.description else []
            return (rows[0] if rows else None) if one else rows
        return self.run(go)

    # badges
    def device(self, id):
        return self.q("select gen, blocked, reset from devices where id = %s", (id,), one=True)

    def register(self, id, uuid, mac, fw, ip, per_hour):
        """A new badge, or one an operator reset. Returns (secret, None) or (None, why)."""
        def go(db):
            db.execute("select pg_advisory_xact_lock(hashtext('ask-tia register ' || %s))", (ip,))
            if db.execute("select count(*) from devices where ip = %s and registered > now() - interval '1 hour'",
                          (ip,)).fetchone()[0] >= per_hour:
                return None, "too many registrations from this address"
            row = db.execute("select gen, blocked, reset from devices where id = %s for update", (id,)).fetchone()
            if row is None:
                db.execute("insert into devices (id, uuid, mac, fw, ip) values (%s, %s, %s, %s, %s)", (id, uuid, mac, fw, ip))
                return secret(id, 0), None
            gen, blocked, reset = row
            if blocked: return None, "blocked"
            if not reset: return None, "already registered"
            db.execute("""update devices set gen = gen + 1, reset = false, mac = %s, fw = %s, ip = %s, registered = now()
                          where id = %s""", (mac, fw, ip, id))
            return secret(id, gen + 1), None
        return self.run(go)

    def seen(self, id):
        self.q("update devices set last_seen = now() where id = %s", (id,))

    def reset(self, id):
        """Let a badge register again (it lost its secret); its current secret stops working now."""
        return bool(self.q("update devices set reset = true, gen = gen + 1 where id = %s returning id", (id,)))

    def block(self, id, blocked=True):
        return bool(self.q("update devices set blocked = %s where id = %s returning id", (blocked, id)))

    def set_unlimited(self, id, unlimited=True):
        return bool(self.q("update devices set unlimited = %s where id = %s returning id", (unlimited, id)))

    # conversations
    def start(self, device, lang, device_day, service_day, longest, shortest):
        """End this badge's open conversation and reserve time for a new one, within today's limits.
        Returns (conversation id, seconds reserved, the daily limit that cut the reservation short or None),
        or (None, 0, the daily limit that is used up)."""
        def go(db):
            db.execute("select pg_advisory_xact_lock(hashtext('ask-tia usage'))")
            db.execute(f"update conversations set ended = beat where ended is null and beat < now() - {STALE}")
            db.execute("update conversations set ended = now() where device = %s and ended is null", (device,))
            if db.execute("select unlimited from devices where id = %s", (device,)).fetchone()[0]:
                row = db.execute("insert into conversations (device, lang, budget) values (%s, %s, %s) returning id",
                                 (device, lang, longest)).fetchone()
                return row[0], longest, None
            mine = float(db.execute(f"select {USED} from conversations where device = %s and {TODAY}", (device,)).fetchone()[0])
            total = float(db.execute(f"select {USED} from conversations where {TODAY}").fetchone()[0])
            left = {"device_day": device_day - mine, "service_day": service_day - total}
            why = min(left, key=left.get)
            budget = int(min(longest, left[why]))
            if budget < shortest: return None, 0, why
            row = db.execute("insert into conversations (device, lang, budget) values (%s, %s, %s) returning id",
                             (device, lang, budget)).fetchone()
            return row[0], budget, why if left[why] < longest else None
        return self.run(go)

    def beat(self, conv):
        """Returns False if the conversation was ended elsewhere (the badge started another one)."""
        return bool(self.q("update conversations set beat = now() where id = %s and ended is null returning id", (conv,)))

    def end(self, conv):
        self.q("update conversations set ended = now() where id = %s and ended is null", (conv,))

    # statistics
    def question(self, device, lang, source, text, query):
        self.q("insert into questions (device, lang, source, text, query) values (%s, %s, %s, %s, %s)",
               (device, lang, source, text[:500], (query or "")[:200]))
