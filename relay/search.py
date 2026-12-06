"""Hybrid search over the Ask Tia knowledge base: vector (OpenAI text-embedding-3-small, 512 dims) and
English full text run in parallel, merged by reciprocal-rank fusion.
   python relay/search.py "how does TiDB scale out" ["TiDB 怎么扩容"]"""
import concurrent.futures as cf, json, os, re, sys, time, urllib.request
import psycopg

def embed(text):
    req = urllib.request.Request("https://api.openai.com/v1/embeddings",
        data=json.dumps({"model": "text-embedding-3-small", "input": text, "dimensions": 512}).encode(),
        headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"], "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))["data"][0]["embedding"]

class Searcher:
    def __init__(self, url):
        self.vdb = psycopg.connect(url, autocommit=True)
        self.tdb = psycopg.connect(url, autocommit=True)
        self.pool = cf.ThreadPoolExecutor(2)

    def _vector(self, text):
        v = embed(text)
        return [p for (p,) in self.vdb.execute(
            "select path from chunks order by embedding <=> %s::vector limit 20", (str(v),)).fetchall()]

    def _text(self, query):
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9_]+", query) if len(w) > 2]
        if not words: return []
        q = " | ".join(words)   # letters, digits and _ only, so it is safe inline (this server takes only literal tsqueries)
        with psycopg.ClientCursor(self.tdb) as cur:
            return [p for (p,) in cur.execute(
                f"select path from chunks where tsv @@ to_tsquery('english', '{q}') "
                f"order by ts_rank_cd(tsv, to_tsquery('english', '{q}')) desc limit 20").fetchall()]

    def search(self, query, original=None, k=4):
        fv = self.pool.submit(self._vector, query + ("\n" + original if original else ""))
        ft = self.pool.submit(self._text, query)
        score = {}
        for lst in (fv.result(), ft.result()):
            for r, p in enumerate(lst): score[p] = score.get(p, 0) + 1 / (60 + r)
        top = sorted(score, key=score.get, reverse=True)[:k]
        if not top: return []
        rows = {r[0]: r for r in self.vdb.execute(
            "select path, title, section, url, body from chunks where path = any(%s)", (top,)).fetchall()}
        return [rows[p][1:] for p in top if p in rows]

if __name__ == "__main__":
    s = Searcher(os.environ["TIA_DATABASE_URL"])
    t = time.time(); rows = s.search(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"{(time.time()-t)*1000:.0f} ms")
    for title, sec, url, body in rows: print(f"- {title} / {sec}  {url}\n    {body[:160]!r}")
