#!/usr/bin/env python3
"""Deploy the Ask Tia relay to Vercel (a container built from relay/Dockerfile).
    set -a; source ~/.tia/.env; set +a
    python3 relay/deploy.py --create   # once: make the Vercel project, writes VERCEL_TIA_PROJECT_ID to ~/.tia/.env
    python3 relay/deploy.py --secrets  # copy OPENAI_API_KEY, TIA_VOICE_ID, TIA_DATABASE_URL, TIA_MASTER_KEY to the project
    python3 relay/deploy.py            # upload relay/ and deploy to production
Needs VERCEL_TOKEN and VERCEL_TEAM_ID in the environment."""
import argparse, hashlib, json, os, sys, time, urllib.error, urllib.request
from pathlib import Path
HERE = Path(__file__).resolve().parent
API = "https://api.vercel.com"; TEAM = os.environ.get("VERCEL_TEAM_ID", ""); NAME = "ask-tia-relay"
FILES = ["Dockerfile", "requirements.txt", "server.py", "prompts.py", "search.py", "store.py", "voicefx.py"]
SECRETS = ["OPENAI_API_KEY", "TIA_VOICE_ID", "TIA_DATABASE_URL", "TIA_MASTER_KEY"]

def call(method, path, token, body=None, data=None, headers=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=data if data is not None else (json.dumps(body).encode() if body is not None else None))
    req.add_header("Authorization", f"Bearer {token}")
    if body is not None: req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items(): req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=120) as r: return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: {e.code} {e.read()[:400].decode(errors='replace')}")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--create", action="store_true"); ap.add_argument("--secrets", action="store_true")
    a = ap.parse_args(); token = os.environ.get("VERCEL_TOKEN", "")
    if not token or not TEAM: sys.exit("VERCEL_TOKEN and VERCEL_TEAM_ID must be set")
    if a.create:
        p = call("POST", f"/v11/projects?teamId={TEAM}", token, {"name": NAME, "framework": "container"})
        env = Path.home() / ".tia/.env"
        env.write_text(env.read_text() + f"\n# Vercel project for the relay\nVERCEL_TIA_PROJECT_ID={p['id']}\n")
        print("project", p["id"]); return
    project = os.environ.get("VERCEL_TIA_PROJECT_ID") or sys.exit("VERCEL_TIA_PROJECT_ID is not set (run --create)")
    if a.secrets:
        env = [{"key": k, "value": os.environ[k], "type": "sensitive", "target": ["production"]} for k in SECRETS]
        call("POST", f"/v10/projects/{project}/env?teamId={TEAM}&upsert=true", token, env)
        print("set", ", ".join(SECRETS)); return
    # Vercel overwrites X-Forwarded-For with the client's address, so the relay may trust it (registration limit).
    call("POST", f"/v10/projects/{project}/env?teamId={TEAM}&upsert=true", token,
         [{"key": "TIA_CLIENT_IP_HEADER", "value": "x-forwarded-for", "type": "plain", "target": ["production"]}])
    refs = []
    for name in FILES:
        data = (HERE / name).read_bytes(); sha = hashlib.sha1(data).hexdigest()
        call("POST", f"/v2/files?teamId={TEAM}", token, data=data, headers={"x-vercel-digest": sha, "Content-Type": "application/octet-stream"})
        refs.append({"file": name, "sha": sha, "size": len(data)})
    d = call("POST", f"/v13/deployments?teamId={TEAM}&skipAutoDetectionConfirmation=1", token,
             {"name": NAME, "project": project, "target": "production", "files": refs})
    print(f"deployment {d['id']}: building https://{d['url']}", flush=True)
    for _ in range(180):
        time.sleep(5); d = call("GET", f"/v13/deployments/{d['id']}?teamId={TEAM}", token)
        if d.get("readyState") in ("READY", "ERROR", "CANCELED"): break
    print(d.get("readyState"), "aliases:", d.get("alias")); sys.exit(0 if d.get("readyState") == "READY" else 1)

if __name__ == "__main__": main()
