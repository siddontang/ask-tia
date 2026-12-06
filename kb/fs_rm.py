"""Delete a folder tree on the tia-kb filesystem, files first, then folders bottom-up.  python kb/fs_rm.py /tia-kb/docs/"""
import concurrent.futures as cf, json, os, sys, urllib.parse, urllib.request
FS = os.environ["TIA_FS_URL"].rstrip("/") + "/v1/fs"; H = {"Authorization": "Bearer " + os.environ["TIA_FS_TOKEN"]}
def call(method, path, q=""):
    req = urllib.request.Request(FS + urllib.parse.quote(path) + q, method=method, headers=H)
    return urllib.request.urlopen(req, timeout=60).read()
def walk(d):
    files, dirs = [], [d]
    for e in json.loads(call("GET", d, "?list")).get("entries", []):
        p = d + e["name"] + ("/" if e["isDir"] else "")
        if e["isDir"]: f, s = walk(p); files += f; dirs += s
        else: files.append(p)
    return files, dirs
files, dirs = walk(sys.argv[1]); print(len(files), "files", len(dirs), "dirs", flush=True)
with cf.ThreadPoolExecutor(16) as ex: list(ex.map(lambda p: call("DELETE", p), files))
for d in sorted(dirs, key=len, reverse=True):
    try: call("DELETE", d)
    except Exception as e: print("dir", d, e)
print("done")
