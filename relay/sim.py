"""Pretend to be a badge (registers once as a test device, fw "sim", left out of the statistics).
    python relay/sim.py URL ask "What is TiDB?" [--lang zh] [--out answer.wav]   tap a question
    python relay/sim.py URL say question_16k.pcm [--out answer.wav]              speak a recorded question
URL is e.g. ws://127.0.0.1:8080/badge or wss://<relay host>/badge."""
import argparse, asyncio, hashlib, hmac, json, time, wave
from pathlib import Path
import aiohttp

KEYS = Path.home() / ".tia/sim-device.json"   # {url or url#n: {"device":..., "secret":...}}

async def sign_in(ws, url, badge=0):
    """Badge n is its own simulated device (runs in parallel need different ones: a badge has one conversation)."""
    n = json.loads((await ws.receive()).data)["n"]
    keys = json.loads(KEYS.read_text()) if KEYS.exists() else {}
    slot = url if badge == 0 else f"{url}#{badge}"
    me = keys.get(slot)
    if me:
        mac = hmac.new(bytes.fromhex(me["secret"]), n.encode(), hashlib.sha256).hexdigest()
        await ws.send_str(json.dumps({"t": "auth", "device": me["device"], "mac": mac}))
    else:
        await ws.send_str(json.dumps({"t": "register", "uuid": f"00000000-0000-4000-8000-{0x517a + (badge << 16):012x}",
                                      "mac": f"02:00:00:{badge:02X}:51:7A", "fw": "sim"}))
    while True:
        d = json.loads((await ws.receive()).data)
        if d["t"] == "registered":
            keys[slot] = {"device": d["device"], "secret": d["secret"]}; KEYS.write_text(json.dumps(keys)); KEYS.chmod(0o600)
        elif d["t"] in ("ready", "denied"):
            return d["t"] == "ready"

async def run(url, question=None, pcm=None, lang=None, timeout=45, badge=0):
    """Returns (Tia's caption text, her audio as PCM16 16 kHz, events)."""
    t0 = time.time(); tia, audio, events, last = "", bytearray(), [], None
    async with aiohttp.ClientSession() as http, http.ws_connect(url, max_msg_size=0) as ws:
        if not await sign_in(ws, url, badge): raise SystemExit("denied")
        if lang: await ws.send_str(json.dumps({"t": "lang", "v": lang}))
        started = False
        async def feed():
            if pcm: await ws.send_str(json.dumps({"t": "start"}))
            frames = [pcm[i:i + 640].ljust(640, b"\0") for i in range(0, len(pcm or b""), 640)]
            while True:   # the badge streams its microphone (silence while Tia speaks) in 20 ms frames
                await ws.send_bytes(frames.pop(0) if frames else bytes(640)); await asyncio.sleep(0.02)
        feeder = None
        while time.time() - t0 < timeout:
            try: m = await ws.receive(timeout=1)
            except asyncio.TimeoutError:
                if last and time.time() - last > 4: break
                continue
            if m.type == aiohttp.WSMsgType.BINARY:
                if started: audio.extend(m.data)
                continue
            if m.type != aiohttp.WSMsgType.TEXT: break
            d = json.loads(m.data)
            if d["t"] == "tia": tia += d["text"]; last = time.time(); continue
            events.append((round(time.time() - t0, 2), d))
            if d["t"] == "limit": break
            if not started and (d["t"] == "suggest" or pcm):
                started = True
                if question: await ws.send_str(json.dumps({"t": "ask", "text": question}, ensure_ascii=False))
                feeder = asyncio.create_task(feed())
        if feeder: feeder.cancel()
    return tia, bytes(audio), events

def wav(pcm, path):
    w = wave.open(path if hasattr(path, "write") else str(path), "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm); w.close()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url"); ap.add_argument("mode", choices=["ask", "say"]); ap.add_argument("what")
    ap.add_argument("--lang"); ap.add_argument("--out")
    a = ap.parse_args()
    tia, audio, events = asyncio.run(run(a.url, a.what if a.mode == "ask" else None,
                                         Path(a.what).read_bytes() if a.mode == "say" else None, a.lang))
    for t, d in events: print(f"{t:6.2f}s", json.dumps(d, ensure_ascii=False))
    print("TIA:", tia)
    if a.out: wav(audio, a.out); print("saved", a.out, f"{len(audio) / 32000:.1f}s")
