"""Ask Tia relay: Sugarat badges <-> GPT-Live (Tia's voice), with TiDB knowledge-base lookups.

Badge protocol (one WebSocket, GET /badge):
  relay -> badge  {"t":"challenge","n":"<hex>"}
  badge -> relay  {"t":"auth","device":"<id>","mac":"<hex HMAC-SHA256(secret, n)>"}       a registered badge
               or {"t":"register","uuid":"<factory uuid>","mac":"AA:BB:CC:DD:EE:FF","fw":"<version>"}   first time
  relay -> badge  {"t":"registered","device":"<id>","secret":"<hex>"} (keep both), then
                  {"t":"ready"} | {"t":"denied"} (then close)
  badge -> relay  {"t":"start"} open a conversation;  {"t":"stop"} end it
                  {"t":"ask","text":"..."} a question tapped on the screen (opens a conversation if needed)
                  {"t":"lang","v":"auto|en|zh|ja"} the language picked on the badge (ends the conversation)
                  binary: PCM16 LE mono 16 kHz from the microphone
  relay -> badge  binary: PCM16 LE mono 16 kHz, Tia's voice
                  {"t":"state","s":"listening|thinking|speaking|idle"}
                  {"t":"you","text":"..."} {"t":"tia","text":"..."}  caption fragments
                  {"t":"suggest","items":["...","...","..."]}  questions to offer for one tap
                  {"t":"limit","why":"device_day|service_day"}  no conversation now (see TIA_*_MIN)
                  {"t":"error","text":"..."}

Environment: OPENAI_API_KEY, TIA_VOICE_ID, TIA_DATABASE_URL, TIA_MASTER_KEY (hex; derives every badge's secret).
Optional: OPENAI_LIVE_MODEL, TIA_QUERY_MODEL, TIA_IDLE_S (5), TIA_DEVICE_DAILY_MIN (30), TIA_SERVICE_DAILY_MIN
(400), TIA_CONVERSATION_MIN (10), TIA_REGISTER_PER_HOUR (5 per address), TIA_START_LANG (en), PORT,
TIA_CLIENT_IP_HEADER: set it (e.g. x-forwarded-for) only behind a proxy that overwrites that header with the client's
address; otherwise the address of the TCP peer is used for the registration limit."""
import asyncio, base64, hmac, json, logging, os, re, secrets, time, array
from aiohttp import web, ClientSession, WSMsgType
import prompts
from search import Searcher
from store import Store, secret
from voicefx import VoiceFX

log = logging.getLogger("tia")
LIVE_URL = "wss://api.openai.com/v1/live/sessions"
env = lambda k, d: float(os.environ.get(k, d))
IDLE_S, DEVICE_DAY_S, SERVICE_DAY_S = env("TIA_IDLE_S", 5), env("TIA_DEVICE_DAILY_MIN", 30) * 60, env("TIA_SERVICE_DAILY_MIN", 400) * 60
CONVERSATION_S, REGISTER_PER_HOUR = env("TIA_CONVERSATION_MIN", 10) * 60, env("TIA_REGISTER_PER_HOUR", 5)
SHORTEST_S, GRACE_S = 60, 30   # no conversation with less than a minute left; she may finish a sentence past the end
IP_HEADER = os.environ.get("TIA_CLIENT_IP_HEADER", "").strip()
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAC = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")

_searcher = _store = None
OPEN = {}   # badge id -> its open Conversation on this relay
def searcher():
    global _searcher
    if _searcher is None: _searcher = Searcher(os.environ["TIA_DATABASE_URL"])
    return _searcher

def store():
    global _store
    if _store is None: _store = Store(os.environ["TIA_DATABASE_URL"])
    return _store

async def db(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)

# ---- what Tia reads and what the badge shows ------------------------------------------------------------------
# Tia says TiDB as "Tie-D-B": she is handed that respelling (prompts.SAY_TIDB) wherever she reads the name, and her
# transcript's respellings are turned back into the names for the captions, even when split across fragments.
FIXES = [(re.compile(r"(?<![A-Za-z])Tie[- ]?(?:D|Dee)[- ]?(?:B|Bee)(?![a-z])", re.I), "TiDB"),
         (re.compile(r"(?<![A-Za-z])Tie[- ]?K[- ]?V(?![a-z])", re.I), "TiKV"), (re.compile(r"(?<![A-Za-z])Tie[- ]?flash", re.I), "TiFlash")]
PARTIAL = re.compile(r"(?<![A-Za-z])(?:T|Ti|Tie(?:[- ]?(?:D(?:ee?)?|K)?[- ]?(?:B(?:ee?)?)?)?|Tie[- ]?f(?:l(?:a(?:sh?)?)?)?)$", re.I)

class Captions:
    def __init__(self): self.held = ""
    def __call__(self, delta, final=False):
        text = self.held + delta; self.held = ""
        for a, b in FIXES: text = a.sub(b, text)
        m = None if final else PARTIAL.search(text)
        if m: text, self.held = text[:m.start()], text[m.start():]
        return text

def respell(text):
    return re.sub(r"(?<![A-Za-z])TiDB", prompts.SAY_TIDB, text)

def language_of(text):
    return "English" if text.isascii() else "the same language as the visitor's question"

STOP = set("the a an and or of to in for on with is are was be do does did how what which when why who can i you my your it its this that from by at as get much many tidb".split())

def excerpt(text, query, limit):
    """The sentences of a doc passage that share the most words with the query, in their original order
    (GPT-Live takes at most ~500 tokens per hand-off, so whole passages don't fit)."""
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2 and w not in STOP}
    sents = [x for x in re.split(r"(?<=[.!?:])\s+", " ".join(text.split())) if x]
    ranked = sorted(range(len(sents)), key=lambda i: (-len(words & set(re.findall(r"[a-z0-9]+", sents[i].lower()))), i))
    keep, used = set(), 0
    for i in ranked:
        if used + len(sents[i]) > limit and keep: continue
        keep.add(i); used += len(sents[i]) + 1
    return " ".join(sents[i] for i in sorted(keep))[:limit]

# ---- one conversation -----------------------------------------------------------------------------------------
class Conversation:
    """One GPT-Live session for one badge conversation. GPT-Live delegates knowledge questions to the client (us):
    we search the docs for what the visitor just said and hand Tia the passages."""
    def __init__(self, badge, http, device, lang, row, budget, cap):
        """row: its conversations row; budget: seconds reserved for it; cap: the daily limit that cut the budget short."""
        self.badge, self.http, self.device, self.lang = badge, http, device, lang
        self.row, self.budget, self.cap = row, budget, cap
        self.ws = self.task = self.followup = None
        self.captions, self.you, self.fx = Captions(), Captions(), VoiceFX()   # Tia's and the visitor's captions
        self.state, self.started, self.last_activity, self.speaking_until = None, time.time(), time.time(), 0
        self.heard = ""                                   # everything the visitor said
        self.utterance, self.tia_spoke = "", True   # the visitor's words since Tia last spoke
        self.reply = ""                                   # Tia's words since the visitor last spoke

    async def send_badge(self, obj):
        try:
            if not self.badge.closed: await asyncio.wait_for(self.badge.send_str(json.dumps(obj, ensure_ascii=False)), 5)
        except (ConnectionError, asyncio.TimeoutError):
            pass   # the badge went away or is not reading; the conversation is closing

    async def set_state(self, s):
        if s == self.state: return
        prev, self.state = self.state, s
        if s == "listening": self.last_activity = time.time()   # the visitor gets the whole idle time to speak
        if prev == "speaking" and self.captions.held: await self.send_badge({"t": "tia", "text": self.captions("", True)})
        if s == "thinking" and self.you.held:
            text = self.you("", True); self.heard += text; self.utterance += text; await self.send_badge({"t": "you", "text": text})
        await self.send_badge({"t": "state", "s": s})
        if prev == "speaking" and s == "listening" and len(self.reply) > 20: self.start_followups()

    async def open(self):
        self.ws = await self.http.ws_connect(LIVE_URL, max_msg_size=0, headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
        await self.ws.send_str(json.dumps({"type": "session.start", "session": {
            "model": os.environ.get("OPENAI_LIVE_MODEL", "gpt-live-1.1"), "instructions": prompts.live(self.lang),
            "audio": {"format": {"type": "audio/pcm", "rate": 16000}, "output": {"voice": {"id": os.environ["TIA_VOICE_ID"]}}},
            "delegation": {"type": "client"}}}))
        self.task = asyncio.create_task(self.pump())
        asyncio.create_task(self.heartbeat()); asyncio.create_task(self.deadline())
        old = OPEN.get(self.device); OPEN[self.device] = self
        if old and old is not self: await old.close()   # the badge's previous conversation on this relay ends now
        await self.set_state("listening")

    @property
    def open_(self):
        return self.ws is not None and not self.ws.closed

    async def deadline(self):
        """End the conversation when its reserved time is up: once Tia is quiet, at most GRACE_S later. Runs on its own
        clock, so a slow or stuck database cannot stretch it."""
        loop = asyncio.get_running_loop(); end = loop.time() + self.budget
        while self.open_ and loop.time() < end + GRACE_S and (loop.time() < end or self.state == "speaking"):
            await asyncio.sleep(min(1, max(end - loop.time(), 0.05)))
        if self.open_:
            log.info("%s: conversation ended by limit %s", self.device, self.cap or "conversation")
            await self.ws.close()   # stop the voice first; telling the badge may be slow
            if self.cap: await self.send_badge({"t": "limit", "why": self.cap})
            await self.close()

    async def heartbeat(self):
        """Keep the conversation row current (its usage) and notice a takeover by another relay. Fails closed: if the
        row cannot be updated twice in a row (about 30 s; a call that hangs 10 s counts as failed), it ends."""
        failures = 0
        while self.open_:
            await asyncio.sleep(15)
            if not self.open_: break
            try:
                if not await asyncio.wait_for(db(store().beat, self.row), 10):
                    log.info("%s: conversation taken over by a newer one", self.device); self.row = None
                    await self.close(); break
                failures = 0
            except Exception:
                failures += 1
                log.warning("heartbeat failed (%d in a row)", failures, exc_info=True)
                if failures >= 2:
                    log.warning("%s: conversation ended: usage cannot be recorded", self.device)
                    await self.send_badge({"t": "error", "text": "voice service unavailable"})
                    await self.close(); break

    async def audio_in(self, pcm):
        if self.open_: await self.ws.send_str(json.dumps({"type": "session.input_audio.append", "audio": base64.b64encode(pcm).decode()}))

    async def quick(self, instructions, text, max_tokens=80):
        """One short call to a small fast model."""
        body = {"model": os.environ.get("TIA_QUERY_MODEL", "gpt-4.1-mini"), "max_output_tokens": max_tokens,
                "instructions": instructions, "input": text}
        async with self.http.post("https://api.openai.com/v1/responses", json=body, timeout=5,
                                  headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}) as r:
            d = await r.json()
        return " ".join(c["text"] for o in d.get("output", []) if o.get("type") == "message" for c in o["content"]).strip()

    def start_followups(self):
        """Follow-up questions for this answer, written while Tia is still speaking so the badge has them the moment
        she stops (once per question)."""
        if self.followup or not self.utterance.strip(): return
        self.followup = asyncio.create_task(self.suggest_followups())

    def new_question(self, text=""):
        """The visitor asks something new: forget the last exchange and its pending follow-ups."""
        self.utterance, self.tia_spoke, self.reply = text, False, ""
        if self.followup: self.followup.cancel(); self.followup = None

    async def suggest_followups(self):
        try:
            lang = prompts.LANGS.get(self.lang) or language_of(self.utterance)
            out = await self.quick(prompts.FOLLOWUPS + f"\nWrite the questions in {lang}.",
                                   f"Visitor: {self.utterance.strip()}\nTia: {self.reply.strip()}", 120)
            cands = [str(x).strip() for x in json.loads(out[out.find("["):out.rfind("]") + 1]) if str(x).strip()]
            # the model often ignores the length limit: keep the ones that fit one line, then the shortest
            fits = lambda q: len(q) <= (28 if q.isascii() else 12)
            items = ([q for q in cands if fits(q)] + sorted((q for q in cands if not fits(q)), key=len))[:3]
            if items: await self.send_badge({"t": "suggest", "items": items})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("follow-up suggestions failed", exc_info=True)

    async def lookup(self, asked, source):
        """Search the docs for a question and record it. Returns the passages as Tia should read them."""
        q, original = asked, None
        try:
            if not q.isascii():   # the docs are English: search with English keywords (~0.5 s)
                try: q, original = (await self.quick("Rewrite as a short English keyword search query for the TiDB "
                                                     "documentation. Output only the query.", q, 40)) or q, q
                except Exception: log.warning("query rewrite failed", exc_info=True)
            rows = await db(searcher().search, q, original, 3)
            log.info("%s: search %r -> %s", self.device, q[:80], [r[0] for r in rows])
            # GPT-Live takes at most 500 tokens per context append: keep the passages to about 1,400 characters
            parts = [f"[{t} — {sec}] {excerpt(b, q, 1400 // max(len(rows), 1) - len(t) - len(sec) - 6)}" for t, sec, u, b in rows]
            content = respell(("From the TiDB docs: " + " ".join(parts)) if parts else "The knowledge base has nothing on this.")
        except Exception:
            log.exception("search failed"); content = "The knowledge base is unavailable right now."
        try: await db(store().question, self.device, self.lang, source, asked, q)
        except Exception: log.warning("question not recorded", exc_info=True)
        return content

    async def ask(self, text):
        """A question tapped on the badge: look it up first (GPT-Live doesn't delegate a question handed to it as
        text) and have Tia answer it aloud from the passages."""
        self.new_question(text); self.last_activity = time.time()
        await self.send_badge({"t": "you", "text": text}); await self.set_state("thinking")
        content = await self.lookup(text, "tap")
        await self.ws.send_str(json.dumps({"type": "session.thinking.append", "delegation_id": None,
            "content": f'The visitor tapped this question on the badge screen: "{respell(text)}". {content}\n'
                       f'Answer it aloud now from these passages, in {prompts.LANGS.get(self.lang) or language_of(text)}.'},
            ensure_ascii=False))

    async def answer(self, delegation_id):
        """GPT-Live delegated a spoken question: look up what the visitor just said and hand Tia the passages."""
        await self.set_state("thinking")
        content = await self.lookup(self.utterance.strip() or self.heard[-200:], "voice")
        await self.ws.send_str(json.dumps({"type": "session.commentary.append", "delegation_id": delegation_id,
                                           "content": content}, ensure_ascii=False))

    async def pump(self):
        try:
            async for m in self.ws:
                if m.type != WSMsgType.TEXT: break
                d = json.loads(m.data); ty = d["type"]
                if ty == "session.output_audio.delta":
                    pcm = base64.b64decode(d["delta"])
                    if max(map(abs, array.array("h", pcm)), default=0) > 600:
                        self.speaking_until = time.time() + 0.6; self.last_activity = time.time()
                        await self.set_state("speaking")
                    elif self.state == "speaking" and time.time() > self.speaking_until:
                        await self.set_state("listening")
                    # Only Tia's speech goes to the badge (GPT-Live streams silence too): the badge mutes its
                    # microphone while her voice is queued, so silence would keep it deaf.
                    out = self.fx(pcm)   # every delta goes through, silence too, so the filters stay in time
                    if self.state == "speaking" and out and not self.badge.closed: await self.badge.send_bytes(out)
                elif ty == "session.output_transcript.delta":
                    self.tia_spoke = True; self.reply += d["delta"]
                    if len(self.reply) >= 60: self.start_followups()   # past her "let me check" opener
                    text = self.captions(d["delta"])
                    if text: await self.send_badge({"t": "tia", "text": text})
                elif ty == "session.input_transcript.delta":
                    # GPT-Live writes what it hears with Tia's respellings too ("Tie-D-B Cloud"): fix it like hers.
                    text = self.you(d["delta"]); self.last_activity = time.time()
                    if self.tia_spoke: self.new_question()
                    self.heard += text; self.utterance += text
                    if text: await self.send_badge({"t": "you", "text": text})
                elif ty == "session.delegation.created":
                    dg = d.get("delegation", {})
                    if dg.get("target") == "client": asyncio.create_task(self.answer(dg.get("id")))
                elif ty == "error" or ty.endswith(".error") or ty == "session.closed":
                    log.warning("live %s", m.data[:300])
                    if ty != "session.closed": await self.send_badge({"t": "error", "text": "voice service error"})
                # Silence ends it (GPT-Live bills silence too), but not while Tia looks something up.
                if self.state != "thinking" and time.time() - self.last_activity > IDLE_S: break
        finally:
            await self.close()

    async def close(self):
        if OPEN.get(self.device) is self: del OPEN[self.device]
        if self.followup: self.followup.cancel(); self.followup = None
        if self.open_:
            try: await self.ws.send_str(json.dumps({"type": "session.close"}))
            except Exception: pass
            await self.ws.close()
        if self.row:
            row, self.row = self.row, None
            try: await db(store().end, row)
            except Exception: log.warning("usage not closed", exc_info=True)
        await self.set_state("idle")

# ---- one badge connection -------------------------------------------------------------------------------------
async def sign_in(ws, request):
    """Challenge-response for a registered badge, or registration for a new one. Returns the badge id or None."""
    n = secrets.token_hex(16); await ws.send_str(json.dumps({"t": "challenge", "n": n}))
    try:
        a = json.loads((await ws.receive(timeout=10)).data)
    except Exception:
        return None
    ip = (request.headers.get(IP_HEADER, "").split(",")[0].strip() if IP_HEADER else "") or request.remote or ""
    if a.get("t") == "register":
        uuid, mac = str(a.get("uuid", "")).lower(), str(a.get("mac", "")).upper()
        if not UUID.match(uuid) or not MAC.match(mac):
            log.warning("bad registration from %s", ip); return None
        device = "sg-" + uuid
        key, why = await db(store().register, device, uuid, mac, str(a.get("fw", ""))[:40], ip, REGISTER_PER_HOUR)
        if not key:
            log.warning("registration of %s from %s refused: %s", device, ip, why); return None
        log.info("registered %s", device)
        await ws.send_str(json.dumps({"t": "registered", "device": device, "secret": key}))
        return device
    device = str(a.get("device", ""))
    row = await db(store().device, device) if device else None
    if not row or row[1] or not hmac.compare_digest(
            hmac.new(bytes.fromhex(secret(device, row[0])), n.encode(), "sha256").hexdigest(), str(a.get("mac", ""))):
        log.warning("denied %s from %s", device, ip); return None
    await db(store().seen, device)
    return device

async def badge(request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20); await ws.prepare(request)
    device = await sign_in(ws, request)
    if not device:
        await ws.send_str(json.dumps({"t": "denied"})); await ws.close(); return ws
    log.info("%s online", device); await ws.send_str(json.dumps({"t": "ready"}))
    conv, lang = None, "auto"

    async def starters():
        items = prompts.STARTERS.get(lang if lang in prompts.LANGS else os.environ.get("TIA_START_LANG", "en"), prompts.STARTERS["en"])
        await ws.send_str(json.dumps({"t": "suggest", "items": items}, ensure_ascii=False))

    async def begin():
        """A new conversation, if this badge and the service are within today's limits (its time is reserved first)."""
        try: row, budget, cap = await db(store().start, device, lang, DEVICE_DAY_S, SERVICE_DAY_S, CONVERSATION_S, SHORTEST_S)
        except Exception:   # no metering, no conversation
            log.exception("usage check failed")
            await ws.send_str(json.dumps({"t": "error", "text": "voice service unavailable"})); return None
        if row is None:
            log.info("%s: no conversation (%s)", device, cap)
            await ws.send_str(json.dumps({"t": "limit", "why": cap})); await ws.send_str(json.dumps({"t": "state", "s": "idle"}))
            return None
        c = Conversation(ws, http, device, lang, row, budget, cap)
        try: await c.open(); return c
        except Exception:
            log.exception("open failed"); await c.close()
            await ws.send_str(json.dumps({"t": "error", "text": "voice service unavailable"})); return None

    await starters()
    async with ClientSession() as http:
        async for m in ws:
            if m.type == WSMsgType.BINARY:
                if conv and conv.open_: await conv.audio_in(m.data)
            elif m.type == WSMsgType.TEXT:
                msg = json.loads(m.data); t = msg.get("t")
                if t == "ask" and str(msg.get("text", "")).strip():
                    if not conv or not conv.open_: conv = await begin()
                    if conv: await conv.ask(str(msg["text"]).strip()[:200])
                elif t == "start":
                    if conv: await conv.close()
                    conv = await begin()
                elif t == "stop" and conv:
                    await conv.close(); conv = None
                elif t == "lang":
                    v = msg.get("v") if msg.get("v") in prompts.LANGS else "auto"
                    if v != lang:
                        lang = v
                        if conv: await conv.close(); conv = None
                        await starters()
            else: break
        if conv: await conv.close()
    log.info("%s offline", device)
    return ws

async def health(request):
    return web.json_response({"ok": True})

def app():
    a = web.Application(); a.router.add_get("/badge", badge); a.router.add_get("/health", health); return a

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    web.run_app(app(), port=int(os.environ.get("PORT", "8080")))
