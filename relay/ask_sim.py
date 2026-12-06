"""Pretend to be the badge and tap a suggested question: python relay/ask_sim.py ws://127.0.0.1:8080/badge ["question"]"""
import asyncio, hashlib, hmac, json, os, sys, time
import aiohttp

async def main(url, question=None):
    t0 = time.time(); log = lambda *a: print(f"{time.time()-t0:6.2f}s", *a, flush=True)
    async with aiohttp.ClientSession() as http, http.ws_connect(url, max_msg_size=0) as ws:
        n = json.loads((await ws.receive()).data)["n"]
        mac = hmac.new(bytes.fromhex(os.environ["TIA_DEVICE_SECRET"]), n.encode(), hashlib.sha256).hexdigest()
        await ws.send_str(json.dumps({"t": "auth", "device": os.environ["TIA_DEVICE_ID"], "mac": mac}))
        tia, first, asked, audio = "", None, None, 0
        async def silence():
            while True: await ws.send_bytes(bytes(640)); await asyncio.sleep(0.02)
        feeder = None
        while time.time() - t0 < 40:
            try: m = await ws.receive(timeout=1)
            except asyncio.TimeoutError: continue
            if m.type == aiohttp.WSMsgType.BINARY:
                audio += len(m.data)
                if asked and first is None: first = time.time(); log(f"FIRST VOICE {first-asked:.2f}s after tap")
                continue
            if m.type != aiohttp.WSMsgType.TEXT: break
            d = json.loads(m.data)
            if d["t"] == "tia": tia += d["text"]; continue
            log(d)
            if d["t"] == "suggest" and asked is None:
                q = question or d["items"][0]; asked = time.time(); log("TAP", q)
                await ws.send_str(json.dumps({"t": "ask", "text": q}, ensure_ascii=False)); feeder = asyncio.create_task(silence())
            elif d["t"] == "suggest": break
        if feeder: feeder.cancel()
    print("TIA:", tia)

asyncio.run(main(*sys.argv[1:3]))
