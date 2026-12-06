"""Check how Tia pronounces TiDB: tap a question as the badge would, record her answer, then ask an audio model.
   python relay/pron_test.py wss://ask-tia-relay.vercel.app/badge "What is TiDB Cloud?" out.wav [lang]"""
import asyncio, base64, hashlib, hmac, io, json, os, sys, time, wave
import aiohttp

JUDGE = """This is a phonetic transcription task for a text-to-speech quality check. Transcribe the clip phonetically: wherever a product/brand name is spoken, spell it exactly as it SOUNDS using simple English respelling with hyphens (for example "tie-dee-bee", "tee-dee-bee", "tidy-bee", "tee-eye-dee-bee"), not its official spelling. Chinese or Japanese speech may be summarized; only the brand names matter. Output JSON: {"names_as_heard": ["..."]}"""

async def record(url, question, lang):
    async with aiohttp.ClientSession() as http, http.ws_connect(url, max_msg_size=0) as ws:
        n = json.loads((await ws.receive()).data)["n"]
        mac = hmac.new(bytes.fromhex(os.environ["TIA_DEVICE_SECRET"]), n.encode(), hashlib.sha256).hexdigest()
        await ws.send_str(json.dumps({"t": "auth", "device": os.environ["TIA_DEVICE_ID"], "mac": mac}))
        if lang: await ws.send_str(json.dumps({"t": "lang", "v": lang}))
        tia, audio, asked, t0, last = "", bytearray(), False, time.time(), None
        async def silence():
            while True: await ws.send_bytes(bytes(640)); await asyncio.sleep(0.02)
        feeder = None
        while time.time() - t0 < 45:
            try: m = await ws.receive(timeout=1)
            except asyncio.TimeoutError:
                if last and time.time() - last > 4: break
                continue
            if m.type == aiohttp.WSMsgType.BINARY:
                if asked: audio.extend(m.data)
                continue
            if m.type != aiohttp.WSMsgType.TEXT: break
            d = json.loads(m.data)
            if d["t"] == "tia": tia += d["text"]; last = time.time()
            elif d["t"] == "suggest" and not asked:
                asked = True; await ws.send_str(json.dumps({"t": "ask", "text": question}, ensure_ascii=False))
                feeder = asyncio.create_task(silence())
            elif d["t"] == "state" and d["s"] == "listening" and tia: last = time.time()
        if feeder: feeder.cancel()
    return tia, bytes(audio)

async def judge(wav):
    body = {"model": "gpt-audio", "modalities": ["text"], "messages": [{"role": "user", "content": [
        {"type": "text", "text": JUDGE}, {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode(), "format": "wav"}}]}]}
    async with aiohttp.ClientSession() as http, http.post("https://api.openai.com/v1/chat/completions", json=body,
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}) as r:
        d = await r.json()
    return d["choices"][0]["message"]["content"] if "choices" in d else d

async def main(url, question, out, lang=None):
    tia, pcm = await record(url, question, lang)
    # trim leading/trailing silence-ish (keep it simple: whole thing)
    buf = io.BytesIO(); w = wave.open(buf, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm); w.close()
    open(out, "wb").write(buf.getvalue())
    print("TIA:", tia); print("JUDGE:", await judge(buf.getvalue()))

if __name__ == "__main__": asyncio.run(main(*sys.argv[1:5]))
