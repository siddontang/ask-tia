# Ask Tia

A voice app for the [Sugarat](https://github.com/SDGOODS/SDGOODS-ESP32S3) ESP32-S3 round badge: tap Tia, TiDB's mascot,
ask her anything about TiDB and TiDB Cloud, and she answers out loud, with captions, from the official TiDB docs.

- Speak, or tap one of the suggested questions; after each answer she suggests a few follow-ups.
- Language pill at the top: Auto (English unless you ask in another language), English, 中文, 日本語.
- Any Sugarat badge with the app installed can use it: the badge registers itself the first time it goes online.
- Side button pauses; swipe down for volume and Exit; the screen dims after 30 s idle and turns off after 60 s.

```
badge  ──WebSocket──▶  relay (relay/)  ──▶  OpenAI GPT-Live (Tia's voice)
 mic/speaker/screen      sign-in, limits,   ──▶  knowledge base: TiDB Cloud Starter (PostgreSQL),
                         doc lookups, stats       free hosted embeddings + full text, from pingcap/docs
```

| Directory | What it is |
| --- | --- |
| `badge/` | The badge firmware (ESP-IDF 5.5.4). `main/apps/ask_tia.cc` is the screen, `components/tia_link/` the relay link. |
| `relay/` | The cloud relay (Python, aiohttp). Protocol in the docstring of `server.py`. |
| `kb/` | Builds the knowledge base from a pingcap/docs checkout. |
| `PROFILE.md` | Tia's character: persona, voice design, pronunciation rules. The prompts in `relay/prompts.py` follow it. |

## Relay

Needs an OpenAI API key with GPT-Live access, a GPT-Live voice designed from the description in `PROFILE.md`, and a
TiDB Cloud Starter with PostgreSQL compatibility (on AWS) for the knowledge base: its `embedding` extension embeds the
docs and the questions in the database with a free hosted model (`tidbcloud_free/cohere/embed-multilingual-v3`), so no
embedding API key is needed. Settings come from the
environment (keep them in a file outside the repo, e.g. `~/.tia/.env`):

| Variable | |
| --- | --- |
| `OPENAI_API_KEY`, `TIA_VOICE_ID` | GPT-Live and Tia's voice |
| `TIA_DATABASE_URL` | Postgres: the knowledge base, badges, usage and questions (tables are created on first use) |
| `TIA_MASTER_KEY` | 64 hex characters; every badge's secret is derived from it. Changing it signs every badge out, and each one then needs `relay/admin.py reset` before it can register again. |
| `TIA_DEVICE_DAILY_MIN` (30), `TIA_SERVICE_DAILY_MIN` (400), `TIA_CONVERSATION_MIN` (10) | Talk-time limits: per badge per day, for the whole service per day (UTC), per conversation. Each conversation reserves its time when it starts, so the daily limits are hard. `relay/admin.py unlimited sg-<uuid>` takes a badge (your own) off the daily limits. |
| `TIA_REGISTER_PER_HOUR` (5) | New badges per client address per hour |
| `TIA_CLIENT_IP_HEADER` | Behind a proxy that overwrites this header with the client's address (Vercel: `x-forwarded-for`, set by `deploy.py`). Unset: the TCP peer's address. |
| `TIA_IDLE_S` (5: seconds of silence that end a conversation; GPT-Live bills silence too), `TIA_START_LANG` (`en`), `OPENAI_LIVE_MODEL`, `TIA_QUERY_MODEL`, `PORT` | Optional |

```
python3 -m venv .venv && .venv/bin/pip install -r relay/requirements.txt
set -a; source ~/.tia/.env; set +a

# knowledge base (incremental; re-run after the docs change)
git clone --depth 1 https://github.com/pingcap/docs.git pingcap-docs
python3 kb/chunk.py pingcap-docs > kb/chunks.jsonl && .venv/bin/python kb/build.py kb/chunks.jsonl
.venv/bin/python kb/eval.py                                   # eyeball the top hits for a fixed question set

.venv/bin/python relay/server.py                              # ws://127.0.0.1:8080/badge
.venv/bin/python relay/sim.py ws://127.0.0.1:8080/badge ask "What is TiDB?"   # act as a badge
.venv/bin/python relay/stats.py 30                            # badges, usage, most asked questions
.venv/bin/python relay/admin.py reset sg-<uuid>                # a badge that lost its secret may register again
```

`relay/Dockerfile` runs it anywhere that keeps WebSockets open; `relay/deploy.py` deploys it to Vercel as a container.

**Which badges can use it.** A badge registers with its factory UUID and MAC address and gets its own secret, which it
keeps in NVS; after that it signs in with HMAC challenge-response. Sugarat badges have no hardware attestation, so this
keeps out casual use but not someone who imitates the protocol: the talk-time limits are what bound the cost. A badge
registers once: a second registration of the same badge is refused, so nobody can take over a registered badge's
identity. If a badge loses its secret (its flash was erased), run `relay/admin.py reset sg-<uuid>` and it registers again
at its next sign-in. `relay/admin.py block sg-<uuid>` shuts one badge out.

**What is recorded.** For the statistics, the relay stores each badge's id, MAC, firmware version and last IP, the
length of each conversation, and the text of each question that Tia looked up in the docs (transcribed by GPT-Live;
the badge's microphone is open during a conversation, so this can include nearby speech). No audio is stored.

**Pronunciation.** GPT-Live tends to spell TiDB out. Tia is handed the respelling "Tie-D-B" wherever she reads the name,
and the captions turn it back into TiDB. `relay/pron_eval.py` scores how she says it with an audio model.

## Badge

```
badge/tools/build.sh                         # -> badge/build/ask_tia.bin and launcher-cover.bin (ESP-IDF 5.5.4)
esptool.py read_flash 0x0 0x2000000 backup.bin                    # keep a full backup first
python3 badge/tools/install_slot.py --port /dev/cu.usbmodem101    # install into the launcher's next free slot
python3 badge/tools/serial_log.py /dev/cu.usbmodem101 30          # device log; tools/drive.py: taps and screenshots
```

The image holds no secret. `TIA_RELAY_WS` at build time points the badge at your own relay (default
`wss://ask-tia-relay.vercel.app/badge`). `install_slot.py` does by hand what the Sugarat launcher's installer does for
apps from the platform store.
`badge/tools/extend_font.py` adds glyphs (e.g. Japanese kanji) to the screen font.

## License

Code: Apache-2.0 (`LICENSE`). The badge platform layer comes from the SDGOODS template (Apache-2.0); see
`badge/LICENSING.md`, `badge/NOTICE` and `badge/TRADEMARK.md` for its notices and third-party components.
TiDB and TiDB Cloud are trademarks of PingCAP. Tia's artwork (`badge/assets`, `badge/main/tianyi/anime.z`) is not
covered by the code license.
