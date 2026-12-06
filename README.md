# Ask Tia

A badge app: talk to Tia, TiDB's mascot, and she answers TiDB questions in her own voice, in the language picked on the badge
(Auto = English unless you ask in another language; or English, 中文, 日本語).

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

## Badge app (`badge/`)

Firmware for the Sugarat (SDGOODS) ESP32-S3 round badge, built on the SDGOODS app template (Apache-2.0, see
`badge/LICENSING.md`; SDGOODS names are trademarks, see `badge/TRADEMARK.md`). `components/tia_link/` talks to the relay;
`main/apps/` is the screen (Tia, captions, tappable questions). Launcher app id `tidb.tia`, installed as the launcher's
second app after TiDB Companion.

    badge/tools/build.sh                                            # -> badge/build/ask_tia.bin (reads ~/.tia/.env)
    esptool read_flash 0x0 0x2000000 backup.bin                     # full backup first
    python3 badge/tools/install_slot.py --port /dev/cu.usbmodem101  # write into launcher slot app_01 (re-run to update)
    python3 badge/tools/serial_log.py                               # device log; badge/tools/drive.py = taps + screenshots

`build.sh` compiles the badge's device id and secret (`TIA_DEVICE_ID`, `TIA_DEVICE_SECRET`) into the image, so never share
`badge/build/`. The relay knows each badge by `TIA_DEVICES`; change a badge's secret there to lock out a lost badge.

On the badge: tap Tia to talk, tap a question to ask it, tap the pill at the top to change language (kept across
restarts), side button pauses, swipe down for volume and Exit. The screen dims after 30 s idle and turns off after 60 s;
a tap or the side button wakes it. `badge/tools/extend_font.py` adds glyphs (Japanese kanji, kana) to the screen font.

Relay settings: `TIA_PITCH_ST` (semitones, default 0), `TIA_START_LANG` (Auto starter questions, `en`), `TIA_IDLE_S` (60).
Tia says TiDB as "Tie-D-B": the relay gives her that respelling and turns it back into TiDB in captions
(`relay/pron_eval.py` scores pronunciation with an audio model).
