"""Score how Tia pronounces TiDB: tap questions in English, Chinese and Japanese, record her answers and ask an
audio model to write the brand names the way they sound. The audio judge is noisy; compare runs, not single answers.
    python relay/pron_eval.py URL [runs]"""
import asyncio, base64, io, json, os, re, sys
import aiohttp
import sim

QUESTIONS = [("What is TiDB Cloud?", None), ("TiDB Cloud 是什么？", None), ("TiDBとは？", "ja")]
JUDGE = """This is a phonetic transcription task for a text-to-speech quality check. Transcribe the clip phonetically: wherever a product/brand name is spoken, spell it exactly as it SOUNDS using simple English respelling with hyphens (for example "tie-dee-bee", "tee-dee-bee", "tidy-bee", "tee-eye-dee-bee"), not its official spelling. Chinese or Japanese speech may be summarized; only the brand names matter. Output JSON: {"names_as_heard": ["..."]}"""

async def judge(wav_bytes):
    body = {"model": "gpt-audio", "modalities": ["text"], "messages": [{"role": "user", "content": [
        {"type": "text", "text": JUDGE}, {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav_bytes).decode(), "format": "wav"}}]}]}
    for _ in range(3):
        try:
            async with aiohttp.ClientSession() as http, http.post("https://api.openai.com/v1/chat/completions", json=body,
                    headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}) as r:
                out = (await r.json())["choices"][0]["message"]["content"]
            return json.loads(re.search(r"\{.*\}", out, re.S)[0])["names_as_heard"]
        except Exception:
            await asyncio.sleep(2)
    return None

async def one(url, q, lang, i, badges):
    badge = await badges.get()   # one simulated badge per run in flight: a badge has one conversation at a time
    try: tia, pcm, _ = await sim.run(url, q, lang=lang, badge=badge)
    finally: badges.put_nowait(badge)
    buf = io.BytesIO(); sim.wav(pcm, buf)
    names = await judge(buf.getvalue()) or []
    tidb = [n for n in names if re.search(r"d[e-]*e?-?b", n.lower()) and not re.search(r"m[ai]y|sequel|ess-kyoo", n.lower())]
    good = [n for n in tidb if re.match(r"\s*(tie|tai|ty)\b|\s*tie-|\s*tai-", n.lower())]
    print(f"{q[:14]:14} run{i}: heard={names} -> {len(good)}/{len(tidb)} right | {tia[:60]!r}", flush=True)
    return len(good), len(tidb)

async def main(url, runs=3):
    badges = asyncio.Queue()
    for b in range(3): badges.put_nowait(b)
    res = await asyncio.gather(*(one(url, q, l, i, badges) for i in range(int(runs)) for q, l in QUESTIONS))
    print(f"TOTAL {sum(r[0] for r in res)}/{sum(r[1] for r in res)} TiDB mentions heard as tie-dee-bee")

if __name__ == "__main__": asyncio.run(main(*sys.argv[1:]))
