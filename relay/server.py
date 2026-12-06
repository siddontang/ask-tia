"""Ask Tia relay: the badge <-> GPT-Live (Tia's voice) with TiDB knowledge-base lookups.

Badge protocol (one WebSocket, GET /badge):
  relay -> badge  {"t":"challenge","n":"<hex>"}
  badge -> relay  {"t":"auth","device":"<id>","mac":"<hex HMAC-SHA256(device secret, n)>"}
  relay -> badge  {"t":"ready"} | {"t":"denied"} (then close)
  badge -> relay  {"t":"start"}  open a conversation;  {"t":"stop"}  end it
  badge -> relay  binary: PCM16 LE mono 16 kHz from the microphone (any frame size, even bytes)
  relay -> badge  binary: PCM16 LE mono 16 kHz, Tia's voice
  relay -> badge  {"t":"state","s":"listening|thinking|speaking|idle"}
                  {"t":"you","text":"..."} {"t":"tia","text":"..."}  caption fragments
                  {"t":"error","text":"..."}
Environment: OPENAI_API_KEY, TIA_VOICE_ID, TIA_DATABASE_URL, TIA_DEVICES ({"<device id>":"<hex secret>"}),
optional OPENAI_LIVE_MODEL, TIA_BACKEND_MODEL, TIA_IDLE_S, PORT."""
import asyncio, base64, hashlib, hmac, json, logging, os, secrets, time, array
from aiohttp import web, ClientSession, WSMsgType
import prompts
from search import Searcher

log = logging.getLogger("tia")
LIVE_URL = "wss://api.openai.com/v1/live/sessions"
IDLE_S = float(os.environ.get("TIA_IDLE_S", "60"))
FIXES = (("Tie-Dee-Bee", "TiDB"), ("Tie-dee-bee", "TiDB"), ("Tie - Dee - Bee", "TiDB"), ("Tie-K-V", "TiKV"), ("Tie-flash", "TiFlash"))
_searcher = None

def searcher():
    global _searcher
    if _searcher is None: _searcher = Searcher(os.environ["TIA_DATABASE_URL"])
    return _searcher

def devices():
    return json.loads(os.environ.get("TIA_DEVICES", "{}"))

def caption(s):
    for a, b in FIXES: s = s.replace(a, b)
    return s

class Conversation:
    """One GPT-Live session for one badge conversation."""
    def __init__(self, badge, http):
        self.badge, self.http, self.ws, self.task = badge, http, None, None
        self.heard, self.last_activity, self.state, self.speaking_until = "", time.time(), None, 0

    async def send_badge(self, obj):
        if not self.badge.closed: await self.badge.send_str(json.dumps(obj, ensure_ascii=False))

    async def set_state(self, s):
        if s != self.state:
            self.state = s; await self.send_badge({"t": "state", "s": s})

    async def open(self):
        self.ws = await self.http.ws_connect(LIVE_URL, max_msg_size=0,
                                             headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
        await self.ws.send_str(json.dumps({"type": "session.start", "session": {
            "model": os.environ.get("OPENAI_LIVE_MODEL", "gpt-live-1.1"), "instructions": prompts.LIVE,
            "audio": {"format": {"type": "audio/pcm", "rate": 16000}, "output": {"voice": {"id": os.environ["TIA_VOICE_ID"]}}},
            "delegation": {"type": "responses", "responses": {
                "model": os.environ.get("TIA_BACKEND_MODEL", "gpt-6-luna"), "instructions": prompts.BACKEND,
                "tools": prompts.TOOLS, "tool_choice": "auto", "parallel_tool_calls": False}}}}))
        self.task = asyncio.create_task(self.pump())
        await self.set_state("listening")

    async def audio_in(self, pcm):
        if self.ws and not self.ws.closed:
            await self.ws.send_str(json.dumps({"type": "session.input_audio.append", "audio": base64.b64encode(pcm).decode()}))

    async def tool(self, item):
        await self.set_state("thinking")
        try:
            q = json.loads(item["arguments"]).get("query", "")
            rows = await asyncio.get_running_loop().run_in_executor(None, searcher().search, q, self.heard[-300:] or None)
            out = {"hits": [{"title": t, "section": s, "text": b[:1500]} for t, s, u, b in rows]}
            log.info("search %r -> %s", q, [h["title"] for h in out["hits"]])
        except Exception as e:
            log.exception("search failed"); out = {"error": "knowledge base unavailable"}
        await self.ws.send_str(json.dumps({"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": item["call_id"], "output": json.dumps(out, ensure_ascii=False)}}))
        await self.ws.send_str(json.dumps({"type": "response.create"}))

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
                    if self.state == "speaking" and not self.badge.closed: await self.badge.send_bytes(pcm)
                elif ty == "session.output_transcript.delta":
                    await self.send_badge({"t": "tia", "text": caption(d["delta"])})
                elif ty == "session.input_transcript.delta":
                    self.heard += d["delta"]; self.last_activity = time.time()
                    await self.send_badge({"t": "you", "text": d["delta"]})
                elif ty == "session.delegation.created":
                    await self.set_state("thinking")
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
    conv = None
    async with ClientSession() as http:
        async for m in ws:
            if m.type == WSMsgType.BINARY:
                if conv and conv.ws and not conv.ws.closed: await conv.audio_in(m.data)
            elif m.type == WSMsgType.TEXT:
                t = json.loads(m.data).get("t")
                if t == "start":
                    if conv: await conv.close()
                    conv = Conversation(ws, http)
                    try: await conv.open()
                    except Exception as e:
                        log.exception("open failed"); await ws.send_str(json.dumps({"t": "error", "text": "voice service unavailable"}))
                elif t == "stop" and conv:
                    await conv.close(); conv = None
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
