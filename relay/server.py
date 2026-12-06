"""Ask Tia relay: the badge <-> GPT-Live (Tia's voice) with TiDB knowledge-base lookups.

Badge protocol (one WebSocket, GET /badge):
  relay -> badge  {"t":"challenge","n":"<hex>"}
  badge -> relay  {"t":"auth","device":"<id>","mac":"<hex HMAC-SHA256(device secret, n)>"}
  relay -> badge  {"t":"ready"} | {"t":"denied"} (then close)
  badge -> relay  {"t":"start"}  open a conversation;  {"t":"stop"}  end it
  badge -> relay  binary: PCM16 LE mono 16 kHz from the microphone (any frame size, even bytes)
  relay -> badge  binary: PCM16 LE mono 16 kHz, Tia's voice
  badge -> relay  {"t":"ask","text":"..."}  a question tapped on the screen (starts a conversation if needed)
  badge -> relay  {"t":"lang","v":"auto|en|zh|ja"}  the language picked on the badge (default auto); ends the
                  current conversation and resends the starter questions in that language
  relay -> badge  {"t":"suggest","items":["...","...","..."]}  questions to offer for one tap
  relay -> badge  {"t":"state","s":"listening|thinking|speaking|idle"}
                  {"t":"you","text":"..."} {"t":"tia","text":"..."}  caption fragments
                  {"t":"error","text":"..."}
Environment: OPENAI_API_KEY, TIA_VOICE_ID, TIA_DATABASE_URL, TIA_DEVICES ({"<device id>":"<hex secret>"}),
optional OPENAI_LIVE_MODEL, TIA_BACKEND_MODEL, TIA_IDLE_S, PORT."""
import asyncio, base64, hashlib, hmac, json, logging, os, re, secrets, time, array
from aiohttp import web, ClientSession, WSMsgType
import prompts
from voicefx import VoiceFX
from search import Searcher

log = logging.getLogger("tia")
LIVE_URL = "wss://api.openai.com/v1/live/sessions"
IDLE_S = float(os.environ.get("TIA_IDLE_S", "60"))
# "client": the relay answers GPT-Live's delegations itself (search the user's words, hand back the passages);
# "responses": a backend model rewrites the query, calls search_tidb_kb and summarises (slower, ~1.5 s more).
DELEGATION = os.environ.get("TIA_DELEGATION", "client")
# Respellings Tia may write in her transcript, turned back into the names for the captions.
FIXES = [(re.compile(r"(?<![A-Za-z])Tie[- ]?(?:D|Dee)[- ]?(?:B|Bee)(?![a-z])", re.I), "TiDB"), (re.compile(r"(?<![A-Za-z])Tie[- ]?K[- ]?V(?![a-z])", re.I), "TiKV"),
         (re.compile(r"(?<![A-Za-z])Tie[- ]?flash", re.I), "TiFlash")]
# A caption fragment that ends like the start of a respelling is held back until the next fragment.
PARTIAL = re.compile(r"(?<![A-Za-z])(?:T|Ti|Tie(?:[- ]?(?:D(?:ee?)?|K)?[- ]?(?:B(?:ee?)?)?)?|Tie[- ]?f(?:l(?:a(?:sh?)?)?)?)$", re.I)
_searcher = None

def searcher():
    global _searcher
    if _searcher is None: _searcher = Searcher(os.environ["TIA_DATABASE_URL"])
    return _searcher

def devices():
    return json.loads(os.environ.get("TIA_DEVICES", "{}"))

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

def caption(s):
    for a, b in FIXES: s = a.sub(b, s)
    return s

class Captions:
    """Tia's caption fragments with the respellings fixed, even when one is split across fragments."""
    def __init__(self): self.held = ""
    def __call__(self, delta, final=False):
        text = caption(self.held + delta); self.held = ""
        m = None if final else PARTIAL.search(text)
        if m: text, self.held = text[:m.start()], text[m.start():]
        return text

def respell(text):
    """What Tia reads: the product names spelled the way she should say them (see prompts.SAY_TIDB)."""
    return re.sub(r"(?<![A-Za-z])TiDB", prompts.SAY_TIDB, text)

def language_of(text):
    return "English" if text.isascii() else "the same language as the visitor's question"

class Conversation:
    """One GPT-Live session for one badge conversation."""
    def __init__(self, badge, http, lang="auto"):
        self.badge, self.http, self.ws, self.task, self.lang = badge, http, None, None, lang
        self.captions = Captions()
        self.heard, self.last_activity, self.state, self.speaking_until = "", time.time(), None, 0
        self.turn = {}
        self.utterance, self.tia_spoke = "", True   # the user's words since Tia last spoke
        self.reply, self.followup = "", None
        self.fx = VoiceFX()   # pitch + brightness for the badge speaker (TIA_PITCH_ST)          # Tia's words since the user last spoke; pending suggestion task   # timing of the current turn: seconds since the user's last words were transcribed

    def mark(self, name):
        if "heard" in self.turn and name not in self.turn: self.turn[name] = round(time.time() - self.turn["heard"], 2)

    async def send_badge(self, obj):
        try:
            if not self.badge.closed: await self.badge.send_str(json.dumps(obj, ensure_ascii=False))
        except ConnectionError:
            pass   # the badge went away; the conversation is closing

    async def set_state(self, s):
        if s != self.state:
            prev, self.state = self.state, s
            if prev == "speaking" and self.captions.held: await self.send_badge({"t": "tia", "text": self.captions("", True)})
            await self.send_badge({"t": "state", "s": s})
            self.mark(s if s != "speaking" or "speaking" not in self.turn else "speaking_again")
            if s == "speaking" and self.followup: self.followup.cancel(); self.followup = None
            if prev == "speaking" and s == "listening" and len(self.reply) > 20 and self.utterance:
                self.followup = asyncio.create_task(self.suggest_followups())
            if prev == "speaking" and s == "listening" and self.turn:
                timing = {k: v for k, v in self.turn.items() if k != "heard"}
                log.info("turn timing %s", timing); await self.send_badge({"t": "timing", **timing})

    async def open(self):
        self.ws = await self.http.ws_connect(LIVE_URL, max_msg_size=0,
                                             headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
        await self.ws.send_str(json.dumps({"type": "session.start", "session": {
            "model": os.environ.get("OPENAI_LIVE_MODEL", "gpt-live-1.1"), "instructions": prompts.live(self.lang),
            "audio": {"format": {"type": "audio/pcm", "rate": 16000}, "output": {"voice": {"id": os.environ["TIA_VOICE_ID"]}}},
            "delegation": {"type": "client"} if DELEGATION == "client" else {"type": "responses", "responses": {
                "model": os.environ.get("TIA_BACKEND_MODEL", "gpt-6-luna"), "instructions": prompts.BACKEND,
                "tools": prompts.TOOLS, "tool_choice": "auto", "parallel_tool_calls": False,
                "reasoning": {"effort": os.environ.get("TIA_BACKEND_EFFORT", "minimal")}, "service_tier": os.environ.get("TIA_BACKEND_TIER", "priority"),
                "text": {"verbosity": "low"}}}}}))
        self.task = asyncio.create_task(self.pump())
        await self.set_state("listening")

    async def audio_in(self, pcm):
        if self.ws and not self.ws.closed:
            await self.ws.send_str(json.dumps({"type": "session.input_audio.append", "audio": base64.b64encode(pcm).decode()}))

    async def tool(self, item):
        await self.set_state("thinking"); self.mark("search_start")
        try:
            q = json.loads(item["arguments"]).get("query", "")
            rows = await asyncio.get_running_loop().run_in_executor(None, searcher().search, q, self.heard[-300:] or None)
            out = {"hits": [{"title": t, "section": s, "text": b[:1500]} for t, s, u, b in rows]}
            self.mark("search_done")
            log.info("search %r -> %s", q, [h["title"] for h in out["hits"]])
        except Exception as e:
            log.exception("search failed"); out = {"error": "knowledge base unavailable"}
        await self.ws.send_str(json.dumps({"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": item["call_id"], "output": json.dumps(out, ensure_ascii=False)}}))
        await self.ws.send_str(json.dumps({"type": "response.create"}))

    async def english_query(self, text):
        """The docs are English: turn a Chinese/Japanese/... question into English keywords (~0.5 s)."""
        return await self.quick("Rewrite as a short English keyword search query for the TiDB documentation. Output only the query.", text, 40)

    async def quick(self, instructions, text, max_tokens=80):
        """One short call to a small fast model."""
        body = {"model": os.environ.get("TIA_QUERY_MODEL", "gpt-4.1-mini"), "max_output_tokens": max_tokens,
                "instructions": instructions, "input": text}
        async with self.http.post("https://api.openai.com/v1/responses", json=body, timeout=5,
                                  headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}) as r:
            d = await r.json()
        return " ".join(c["text"] for o in d.get("output", []) if o.get("type") == "message" for c in o["content"]).strip()

    async def suggest_followups(self):
        await asyncio.sleep(1.2)   # she may only be pausing between sentences
        try:
            lang = prompts.LANGS.get(self.lang) or language_of(self.utterance)
            out = await self.quick(prompts.FOLLOWUPS + f"\nWrite the questions in {lang}.",
                                   f"Visitor: {self.utterance.strip()}\nTia: {self.reply.strip()}", 120)
            cands = [str(x).strip() for x in json.loads(out[out.find("["):out.rfind("]") + 1]) if str(x).strip()]
            # the model often ignores the length limit: keep the ones that fit one line, then the shortest
            fits = lambda q: len(q) <= (28 if q.isascii() else 12)
            items = ([q for q in cands if fits(q)] + sorted((q for q in cands if not fits(q)), key=len))[:3]
            if items: await self.send_badge({"t": "suggest", "items": items}); log.info("suggest %s", items)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("follow-up suggestions failed", exc_info=True)

    async def ask(self, text):
        """A question tapped on the badge: treat it as what the user said and have Tia answer it aloud."""
        self.utterance, self.tia_spoke, self.reply = text, False, ""
        self.turn = {"heard": time.time()}
        await self.send_badge({"t": "you", "text": text})
        await self.ws.send_str(json.dumps({"type": "session.thinking.append", "delegation_id": None,
            "content": f'The visitor tapped this question on the badge screen: "{respell(text)}". Answer it aloud now, in '
                       f'{prompts.LANGS.get(self.lang) or language_of(text)}.'},
            ensure_ascii=False))

    async def answer(self, delegation_id):
        """Client delegation: look up what the user just asked and give Tia the passages to answer from."""
        await self.set_state("thinking"); self.mark("search_start")
        q = self.utterance.strip() or self.heard[-200:]
        try:
            original = None
            if not q.isascii():
                try: q, original = (await self.english_query(q)) or q, q
                except Exception: log.warning("query rewrite failed", exc_info=True)
            rows = await asyncio.get_running_loop().run_in_executor(None, searcher().search, q, original, 3)
            parts = [f"[{t} — {sec}] {excerpt(b, q, 620)}" for t, sec, u, b in rows]
            content = respell(("From the TiDB docs: " + " ".join(parts)) if parts else "The knowledge base has nothing on this.")
            log.info("search %r -> %s", q[:80], [r[0] for r in rows])
        except Exception:
            log.exception("search failed"); content = "The knowledge base is unavailable right now."
        self.mark("search_done")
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
                    out = self.fx(pcm)   # every delta goes through, silence too, so the effect stays in time
                    if self.state == "speaking" and out and not self.badge.closed: await self.badge.send_bytes(out)
                elif ty == "session.output_transcript.delta":
                    self.tia_spoke = True; self.reply += d["delta"]
                    text = self.captions(d["delta"])
                    if text: await self.send_badge({"t": "tia", "text": text})
                elif ty == "session.input_transcript.delta":
                    self.heard += d["delta"]; self.last_activity = time.time()
                    if self.tia_spoke: self.utterance, self.tia_spoke, self.reply = "", False, ""
                    self.utterance += d["delta"]
                    if self.state != "speaking" and "speaking" in self.turn: self.turn = {}
                    self.turn["heard"] = time.time()
                    await self.send_badge({"t": "you", "text": d["delta"]})
                elif ty == "session.delegation.created":
                    self.mark("delegated"); await self.set_state("thinking")
                    dg = d.get("delegation", {})
                    if dg.get("target") == "client": asyncio.create_task(self.answer(dg.get("id")))
                elif ty == "response.event":
                    e = d["event"]
                    if e.get("type") == "response.output_item.done" and e.get("item", {}).get("type") == "function_call":
                        asyncio.create_task(self.tool(e["item"]))
                    elif e.get("type") in ("response.failed", "error"):
                        log.warning("backend %s", json.dumps(e)[:300])
                elif ty == "error" or ty.endswith(".error") or ty == "session.closed":
                    log.warning("live %s", m.data[:300])
                    if ty != "session.closed": await self.send_badge({"t": "error", "text": "voice service error"})
                if time.time() - self.last_activity > IDLE_S: break
        finally:
            await self.close()

    async def close(self):
        if self.followup: self.followup.cancel(); self.followup = None
        if self.ws and not self.ws.closed:
            try: await self.ws.send_str(json.dumps({"type": "session.close"}))
            except Exception: pass
            await self.ws.close()
        await self.set_state("idle")

async def badge(request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20); await ws.prepare(request)
    n = secrets.token_hex(16); await ws.send_str(json.dumps({"t": "challenge", "n": n}))
    try:
        m = await ws.receive(timeout=10); a = json.loads(m.data)
        secret = devices().get(a.get("device", ""))
        ok = bool(secret) and hmac.compare_digest(hmac.new(bytes.fromhex(secret), n.encode(), hashlib.sha256).hexdigest(), a.get("mac", ""))
    except Exception:
        ok, a = False, {}
    if not ok:
        log.warning("denied %s from %s", a.get("device"), request.remote)
        await ws.send_str(json.dumps({"t": "denied"})); await ws.close(); return ws
    log.info("badge %s online", a["device"]); await ws.send_str(json.dumps({"t": "ready"}))
    conv, lang = None, "auto"
    async def starters():
        items = prompts.STARTERS.get(lang if lang in prompts.LANGS else os.environ.get("TIA_START_LANG", "en"), prompts.STARTERS["en"])
        await ws.send_str(json.dumps({"t": "suggest", "items": items}, ensure_ascii=False))
    await starters()
    async with ClientSession() as http:
        async for m in ws:
            if m.type == WSMsgType.BINARY:
                if conv and conv.ws and not conv.ws.closed: await conv.audio_in(m.data)
            elif m.type == WSMsgType.TEXT:
                msg = json.loads(m.data); t = msg.get("t")
                if t == "ask" and str(msg.get("text", "")).strip():
                    if not conv or not conv.ws or conv.ws.closed:
                        conv = Conversation(ws, http, lang)
                        try: await conv.open()
                        except Exception:
                            log.exception("open failed"); conv = None
                            await ws.send_str(json.dumps({"t": "error", "text": "voice service unavailable"})); continue
                    await conv.ask(str(msg["text"]).strip()[:200])
                elif t == "start":
                    if conv: await conv.close()
                    conv = Conversation(ws, http, lang)
                    try: await conv.open()
                    except Exception as e:
                        log.exception("open failed"); await ws.send_str(json.dumps({"t": "error", "text": "voice service unavailable"}))
                elif t == "stop" and conv:
                    await conv.close(); conv = None
                elif t == "lang":
                    v = msg.get("v") if msg.get("v") in prompts.LANGS else "auto"
                    if v != lang:
                        lang = v; log.info("badge %s language %s", a["device"], lang)
                        if conv: await conv.close(); conv = None
                        await starters()
            else: break
        if conv: await conv.close()
    log.info("badge %s offline", a["device"])
    return ws

async def health(request):
    return web.json_response({"ok": True})

def app():
    a = web.Application(); a.router.add_get("/badge", badge); a.router.add_get("/health", health); return a

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    web.run_app(app(), port=int(os.environ.get("PORT", "8080")))
