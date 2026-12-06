# Ask Tia

A badge app: talk to Tia, TiDB's mascot, and she answers TiDB questions in your language, in her own voice.

- `PROFILE.md` — Tia's character (the source for prompts and voice). `DESIGN.md` — the design.
- `kb/` — the knowledge base: `chunk.py` picks and cuts the pingcap/docs checkout, `build.py` writes one file per doc to the
  tia-kb TiDB Cloud Filesystem and the search index (pgvector + full text) to the `tia_kb` database, `search.py` hybrid search,
  `eval.py` a fixed question set.
- `relay/` — the cloud relay (`server.py`, protocol in its docstring) the badge talks to: device check, GPT-Live with Tia's
  voice, knowledge-base lookups via delegation. `badge_sim.py` plays a recorded question as if it were the badge.
  Deployed at https://ask-tia-relay.vercel.app (`relay/deploy.py`).

All settings and secrets live in `~/.tia/.env` (never in this repo).

    git clone --depth 1 https://github.com/pingcap/docs.git pingcap-docs
    python3 -m venv .venv && .venv/bin/pip install aiohttp "psycopg[binary]"
    set -a; source ~/.tia/.env; set +a
    python3 kb/chunk.py pingcap-docs > kb/chunks.jsonl && .venv/bin/python kb/build.py kb/chunks.jsonl   # update the KB
    .venv/bin/python kb/eval.py
    .venv/bin/python relay/badge_sim.py wss://ask-tia-relay.vercel.app/badge relay/q4_16k.pcm out.wav
    VERCEL_TOKEN=... VERCEL_TEAM_ID=... python3 relay/deploy.py                                          # deploy the relay
