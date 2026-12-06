"""Ask Tia one recorded question over GPT-Live with knowledge-base delegation; print the event timeline.
   set -a; source ~/.tia/.env; set +a; .venv/bin/python relay/live_test.py relay/q3.pcm out.wav"""
import asyncio, base64, json, os, sys, time, wave, array
import aiohttp
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kb")); sys.path.insert(0, os.path.dirname(__file__))
from search import Searcher
import prompts
S = Searcher(os.environ["TIA_DATABASE_URL"])
def log(t0, *a): print(f"{time.time()-t0:6.2f}s", *a, flush=True)

async def main(pcm_path, out_path):
    pcm = open(pcm_path, "rb").read(); out = bytearray(); t0 = time.time(); t_end = None; first = None; said = ""; heard = ""
    async with aiohttp.ClientSession() as http, http.ws_connect(os.environ["OPENAI_LIVE_URL"], max_msg_size=0,
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}) as ws:
        await ws.send_str(json.dumps({"type": "session.start", "session": {
            "model": os.environ.get("OPENAI_LIVE_MODEL", "gpt-live-1.1"), "instructions": prompts.LIVE,
            "audio": {"format": {"type": "audio/pcm", "rate": 24000}, "output": {"voice": {"id": os.environ["TIA_VOICE_ID"]}}},
            "delegation": {"type": "responses", "responses": {"model": "gpt-6-luna", "instructions": prompts.BACKEND,
                           "tools": prompts.TOOLS, "tool_choice": "auto", "parallel_tool_calls": False}}}}))
        async def feed():
            nonlocal t_end
            await asyncio.sleep(0.5)
            seq = pcm + bytes(48000)
            for i in range(0, len(seq), 4800):
                await ws.send_str(json.dumps({"type": "session.input_audio.append", "audio": base64.b64encode(seq[i:i+4800]).decode()}))
                if i + 4800 >= len(pcm) and t_end is None: t_end = time.time(); log(t0, "question ends")
                await asyncio.sleep(0.1)
            while True:
                await ws.send_str(json.dumps({"type": "session.input_audio.append", "audio": base64.b64encode(bytes(4800)).decode()}))
                await asyncio.sleep(0.1)
        feeder = asyncio.create_task(feed()); last = None
        while time.time() - t0 < 60 and not (last and time.time() - last > 4):
            try: m = await ws.receive(timeout=2)
            except asyncio.TimeoutError: continue
            if m.type != aiohttp.WSMsgType.TEXT: log(t0, "closed", m.data); break
            d = json.loads(m.data); ty = d["type"]
            if ty == "session.output_audio.delta":
                b = base64.b64decode(d["delta"])
                if t_end: out.extend(b)
                if t_end and first is None and max(abs(x) for x in array.array("h", b)) > 800:
                    first = time.time(); log(t0, f"FIRST VOICE {first - t_end:.2f}s after question")
            elif ty == "session.output_transcript.delta": said += d["delta"]; last = time.time()
            elif ty == "session.input_transcript.delta": heard += d["delta"]
            elif ty == "response.event":
                e = d["event"]
                if e["type"] == "response.output_item.done" and e["item"].get("type") == "function_call":
                    it = e["item"]; q = json.loads(it["arguments"])["query"]; ts = time.time()
                    rows = S.search(q, heard or None)
                    hits = [{"title": t, "section": s, "text": b[:1500]} for t, s, u, b in rows]
                    log(t0, f"TOOL search_tidb_kb({q!r}) -> {len(hits)} hits in {time.time()-ts:.2f}s: {[h['title'] for h in hits]}")
                    await ws.send_str(json.dumps({"type": "response.item.create", "item": {"type": "function_call_output",
                                                  "call_id": it["call_id"], "output": json.dumps({"hits": hits}, ensure_ascii=False)}}))
                    await ws.send_str(json.dumps({"type": "response.create"}))
                elif e["type"] in ("response.completed", "response.failed", "error"):
                    log(t0, "backend", e["type"], json.dumps(e)[:300] if e["type"] != "response.completed" else "")
                elif e["type"] == "response.output_text.done":
                    log(t0, "backend text:", e.get("text", "")[:300])
            elif ty in ("session.delegation.created", "session.started", "error") or ty.endswith(".error"):
                log(t0, ty, json.dumps(d)[:300] if ty != "session.started" else "")
        feeder.cancel()
        try: await ws.send_str(json.dumps({"type": "session.close"}))
        except Exception: pass
    print("HEARD:", heard); print("SAID:", said)
    w = wave.open(out_path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(out)); w.close()

asyncio.run(main(sys.argv[1], sys.argv[2]))
