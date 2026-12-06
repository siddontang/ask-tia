"""Pretend to be the badge: authenticate, start a conversation, speak a recorded question, record Tia.
   python relay/badge_sim.py ws://127.0.0.1:8080/badge relay/q3_16k.pcm out.wav"""
import asyncio, hashlib, hmac, json, os, sys, time, wave, array
import aiohttp

async def main(url, pcm_path, out_path):
    pcm = open(pcm_path, "rb").read(); out = bytearray(); t0 = time.time(); t_end = None; first = None; tia = ""; you = ""
    def log(*a): print(f"{time.time()-t0:6.2f}s", *a, flush=True)
    async with aiohttp.ClientSession() as http, http.ws_connect(url, max_msg_size=0) as ws:
        n = json.loads((await ws.receive()).data)["n"]
        mac = hmac.new(bytes.fromhex(os.environ["TIA_DEVICE_SECRET"]), n.encode(), hashlib.sha256).hexdigest()
        await ws.send_str(json.dumps({"t": "auth", "device": os.environ["TIA_DEVICE_ID"], "mac": mac}))
        log(json.loads((await ws.receive()).data)); await ws.send_str(json.dumps({"t": "start"}))
        async def feed():
            nonlocal t_end
            await asyncio.sleep(0.8)
            for i in range(0, len(pcm) + 32000, 640):          # 20 ms frames, like the badge
                await ws.send_bytes((pcm[i:i+640] if i < len(pcm) else b"").ljust(640, b"\0"))
                if i + 640 >= len(pcm) and t_end is None: t_end = time.time(); log("question ends")
                await asyncio.sleep(0.02)
            while True:
                await ws.send_bytes(bytes(640)); await asyncio.sleep(0.02)
        f = asyncio.create_task(feed()); last = None
        while time.time() - t0 < 45 and not (last and time.time() - last > 10):
            try: m = await ws.receive(timeout=2)
            except asyncio.TimeoutError: continue
            if m.type == aiohttp.WSMsgType.BINARY:
                if t_end:
                    out.extend(m.data)
                    if first is None and max(map(abs, array.array("h", m.data)), default=0) > 800:
                        first = time.time(); log(f"FIRST VOICE {first - t_end:.2f}s")
            elif m.type == aiohttp.WSMsgType.TEXT:
                d = json.loads(m.data)
                if d["t"] == "tia": tia += d["text"]; last = time.time()
                elif d["t"] == "you": you += d["text"]
                else: log(d)
            else: log("closed"); break
        f.cancel(); await ws.send_str(json.dumps({"t": "stop"}))
    print("YOU:", you); print("TIA:", tia)
    w = wave.open(out_path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(bytes(out)); w.close()

asyncio.run(main(*sys.argv[1:4]))
