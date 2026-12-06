"""Pick TiDB / TiDB Cloud docs from the pingcap/docs checkout and cut them into chunks.
   python kb/chunk.py pingcap-docs > kb/chunks.jsonl"""
import json, os, re, sys
ROOT = sys.argv[1]
TOCS = ["TOC-tidb-cloud-starter.md", "TOC-tidb-cloud.md", "TOC-ai.md", "TOC-develop.md", "TOC.md"]
SKIP = re.compile(r"^/(releases|tidb-cloud/releases|media)/|release-notes|/credits\.md$")
VARS = {".starter": "TiDB Cloud Starter", ".essential": "TiDB Cloud Essential", ".premium": "TiDB Cloud Premium",
        ".dedicated": "TiDB Cloud Dedicated", ".tidb-x": "TiDB X"}
MAX, MIN = 2400, 400

def url(p):
    name = os.path.splitext(os.path.basename(p))[0]
    if p.startswith("/tidb-cloud/"): return f"https://docs.pingcap.com/tidbcloud/{name}"
    if p.startswith("/ai/"): return f"https://docs.pingcap.com/ai/{name}"
    if p.startswith("/develop/"): return f"https://docs.pingcap.com/developer/{name}"
    return f"https://docs.pingcap.com/tidb/stable/{name}"

def clean(t):
    t = re.sub(r"^---\n.*?\n---\n", "", t, flags=re.S)
    t = re.sub(r"\{\{\{\s*(\.[\w-]+)\s*\}\}\}", lambda m: VARS.get(m.group(1), m.group(1)[1:]), t)
    t = re.sub(r"```.*?```", lambda m: m.group(0) if m.group(0).count("\n") <= 8 else "(code example omitted)", t, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"</?[A-Za-z][^>]*>", "", t)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = "\n".join(l.strip() for l in t.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", t).strip()

paths, seen = [], set()
for toc in TOCS:
    for p in re.findall(r"\]\((/[^)#]+\.md)", open(os.path.join(ROOT, toc)).read()):
        if p not in seen and not SKIP.search(p) and os.path.exists(ROOT + p):
            seen.add(p); paths.append(p)

for p in paths:
    raw = open(ROOT + p, encoding="utf8").read()
    m = re.search(r"^title:\s*(.+)$", raw, re.M)
    title = (m.group(1).strip().strip("'\"") if m else os.path.basename(p))
    title = re.sub(r"\{\{\{\s*(\.[\w-]+)\s*\}\}\}", lambda m: VARS.get(m.group(1), m.group(1)[1:]), title)
    body = clean(raw)
    secs, cur, head = [], [], title
    for line in body.split("\n"):
        h = re.match(r"^(#{1,3})\s+(.*)", line)
        if h and cur:
            secs.append((head, "\n".join(cur).strip())); cur = []
        if h: head = h.group(2).strip()
        cur.append(line)
    if cur: secs.append((head, "\n".join(cur).strip()))
    # merge small sections, split big ones
    out, buf, bhead = [], "", None
    for hd, tx in secs:
        if len(buf) + len(tx) < MAX:
            buf = (buf + "\n\n" + tx).strip(); bhead = bhead or hd
        else:
            if buf: out.append((bhead, buf))
            while len(tx) > MAX:
                cut = tx.rfind("\n\n", 0, MAX); cut = cut if cut > MIN else MAX
                out.append((hd, tx[:cut])); tx = tx[cut:].strip()
            buf, bhead = tx, hd
    if buf: out.append((bhead, buf))
    for i, (hd, tx) in enumerate(out):
        if len(tx) < 80: continue
        print(json.dumps({"doc": p, "n": i, "title": title, "section": hd, "url": url(p), "text": tx}, ensure_ascii=False))
