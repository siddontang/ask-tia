"""Score Tia's TiDB pronunciation over several runs: python relay/pron_eval.py ws://127.0.0.1:8091/badge [runs]
Each run taps a question (en / zh / ja), records the answer and asks an audio model how the names sounded."""
import asyncio, io, json, re, sys, wave
import pron_test

QUESTIONS = [("What is TiDB Cloud?", None), ("TiDB Cloud 是什么？", None), ("TiDBとは？", "ja")]
import os
if os.environ.get("ONLY"): QUESTIONS = [q for q in QUESTIONS if q[0].startswith(os.environ["ONLY"])]

LIMIT = None

async def one(url, q, lang, i):
    async with LIMIT: tia, pcm = await pron_test.record(url, q, lang)
    buf = io.BytesIO(); w = wave.open(buf, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm); w.close()
    for _ in range(3):
        try: out = await pron_test.judge(buf.getvalue())
        except Exception as e: out = repr(e); await asyncio.sleep(2)
        m = re.search(r"\{.*\}", str(out), re.S)
        if m:
            try: names = json.loads(m[0])["names_as_heard"]; break
            except Exception: pass
    else: names = None
    tidb = [n for n in (names or []) if re.search(r"d[e-]*e?-?b", n.lower()) and not re.search(r"m[ai]y|sequel|ess-kyoo", n.lower())]
    good = [n for n in tidb if re.match(r"\s*(tie|tai|ty)\b|\s*tie-|\s*tai-", n.lower())]
    print(f"{q[:14]:14} run{i}: heard={names} -> {len(good)}/{len(tidb)} right | {tia[:60]!r}", flush=True)
    return len(good), len(tidb)

async def main(url, runs=3):
    global LIMIT; LIMIT = asyncio.Semaphore(3)
    res = await asyncio.gather(*(one(url, q, l, i) for i in range(int(runs)) for q, l in QUESTIONS))
    g = sum(r[0] for r in res); t = sum(r[1] for r in res)
    print(f"TOTAL {g}/{t} TiDB mentions heard as tie-dee-bee")

asyncio.run(main(*sys.argv[1:]))
