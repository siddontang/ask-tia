"""(Re)build the search index in TIA_DATABASE_URL (incremental) and, if TIA_FS_URL/TIA_FS_TOKEN are set, keep a readable
copy of each doc in a TiDB Cloud filesystem.
   set -a; source ~/.tia/.env; set +a; .venv/bin/python kb/build.py kb/chunks.jsonl [--allow-removals]
The input is the whole knowledge base: chunks (and docs) missing from it are removed from the index and the filesystem.
It refuses to remove more than a fifth of the index unless --allow-removals is given, so a truncated or empty chunks
file cannot wipe it."""
import concurrent.futures as cf, hashlib, json, os, sys, time, urllib.error, urllib.parse, urllib.request
import psycopg
OPENAI = os.environ["OPENAI_API_KEY"]
FS, FST = (os.environ["TIA_FS_URL"].rstrip("/") + "/v1/fs", os.environ["TIA_FS_TOKEN"]) if os.environ.get("TIA_FS_URL") else (None, None)
MODEL, DIM = "text-embedding-3-small", 512
args = [a for a in sys.argv[1:] if not a.startswith("--")]
ALLOW_REMOVALS = "--allow-removals" in sys.argv
if len(args) != 1: raise SystemExit(__doc__)
rows = [json.loads(l) for l in open(args[0]) if l.strip()]
if not rows: raise SystemExit("no chunks in the input: nothing to build (the index is left as it is)")
# Search index: one row per chunk. Filesystem: one file per doc (the free FS allows 2000 files).
docs = {}
for r in rows:
    r["path"] = r["doc"][:-3] + f"#{r['n']:03d}"
    r["sha"] = hashlib.sha256(f"{r['title']}|{r['section']}|{r['url']}|{r['text']}".encode()).hexdigest()
    d = docs.setdefault(r["doc"], {"path": "/tia-kb/docs" + r["doc"], "parts": [], "url": r["url"], "title": r["title"]})
    d["parts"].append(f"## {r['section']}\n\n{r['text']}")
for d in docs.values():
    d["file"] = f"---\ntitle: {d['title']}\nsource: {d['url']}\n---\n\n" + "\n\n".join(d["parts"]) + "\n"
    d["sha"] = hashlib.sha256(d["file"].encode()).hexdigest()

def fs(method, path, data=None):
    for a in range(4):
        try:
            req = urllib.request.Request(FS + urllib.parse.quote(path), data=data, method=method,
                                         headers={"Authorization": "Bearer " + FST})
            urllib.request.urlopen(req, timeout=60).read(); return
        except urllib.error.HTTPError as e:
            if method == "DELETE" and e.code == 404: return
            if a == 3: raise
        except Exception:
            if a == 3: raise
        time.sleep(2 ** a)

def embed(texts):
    body = json.dumps({"model": MODEL, "input": texts, "dimensions": DIM}).encode()
    for a in range(5):
        try:
            req = urllib.request.Request("https://api.openai.com/v1/embeddings", data=body,
                                         headers={"Authorization": "Bearer " + OPENAI, "Content-Type": "application/json"})
            return [d["embedding"] for d in json.load(urllib.request.urlopen(req, timeout=120))["data"]]
        except Exception:
            if a == 4: raise
            time.sleep(2 ** a)

db = psycopg.connect(os.environ["TIA_DATABASE_URL"], autocommit=True)
db.execute("create extension if not exists vector")
db.execute(f"""create table if not exists chunks (
  path text primary key, sha text not null, title text, section text, url text, body text,
  embedding vector({DIM}), tsv tsvector generated always as (to_tsvector('english', coalesce(title,'')||' '||coalesce(section,'')||' '||body)) stored)""")
db.execute("create table if not exists fs_files (path text primary key, sha text not null)")
fs_have = dict(db.execute("select path, sha from fs_files").fetchall())
fs_todo = [d for d in docs.values() if FS and fs_have.get(d["path"]) != d["sha"]]
fs_gone = sorted(set(fs_have) - {d["path"] for d in docs.values()}) if FS else []
row = db.execute("select vector_dims(embedding) from chunks where embedding is not null limit 1").fetchone()
if row and row[0] != DIM:
    raise SystemExit(f"chunks.embedding is not vector({DIM}): drop table chunks and run again (re-embeds everything)")
have = dict(db.execute("select path, sha from chunks").fetchall())
todo = [r for r in rows if have.get(r["path"]) != r["sha"]]
gone = set(have) - {r["path"] for r in rows}
print(f"{len(docs)} docs ({len(fs_todo)} to write, {len(fs_gone)} to delete), "
      f"{len(rows)} chunks ({len(todo)} new/changed, {len(gone)} removed)", flush=True)
if len(gone) > len(have) / 5 and not ALLOW_REMOVALS:
    raise SystemExit(f"the input drops {len(gone)} of {len(have)} indexed chunks; if that is intended, run again with "
                     "--allow-removals (nothing was changed)")

def put_doc(d):
    fs("PUT", d["path"], d["file"].encode()); return d
with cf.ThreadPoolExecutor(8) as ex:
    for i, d in enumerate(ex.map(put_doc, fs_todo)):
        db.execute("insert into fs_files values (%s,%s) on conflict (path) do update set sha=excluded.sha", (d["path"], d["sha"]))
        if i % 200 == 0: print("fs", i, flush=True)
B = 64
for i in range(0, len(todo), B):
    batch = todo[i:i + B]
    vecs = embed([f"{r['title']} — {r['section']}\n{r['text']}"[:8000] for r in batch])
    with db.cursor() as cur:
        cur.executemany("""insert into chunks (path, sha, title, section, url, body, embedding) values (%s,%s,%s,%s,%s,%s,%s::vector)
            on conflict (path) do update set sha=excluded.sha, title=excluded.title, section=excluded.section,
            url=excluded.url, body=excluded.body, embedding=excluded.embedding""",
            [(r["path"], r["sha"], r["title"], r["section"], r["url"], r["text"], str(v)) for r, v in zip(batch, vecs)])
    if i % 640 == 0: print("db", i, flush=True)
for p in gone: db.execute("delete from chunks where path=%s", (p,))
for p in fs_gone:
    fs("DELETE", p); db.execute("delete from fs_files where path=%s", (p,))
for ddl in ("create index if not exists chunks_vec on chunks using hnsw (embedding vector_cosine_ops)",
            "create index if not exists chunks_tsv on chunks using gin (tsv)"):
    try: db.execute(ddl)
    except Exception as e: print("index skipped (exact scan is fine at this size):", str(e)[:120])
print("done", db.execute("select count(*) from chunks").fetchone()[0])
