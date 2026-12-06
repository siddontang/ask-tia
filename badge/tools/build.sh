#!/usr/bin/env bash
# Build the Ask Tia badge app: tools/build.sh  ->  build/ask_tia.bin and build/launcher-cover.bin
# Loads the relay address and this badge's identity from ~/.tia/.env (never committed).
set -eo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "${TIA_ENV:-$HOME/.tia/.env}"; set +a
cover_python="$(command -v python3)"   # needs Pillow; ESP-IDF's own Python (on PATH below) does not have it
tool_root="${SUGARAT_TOOL_ROOT:-$HOME/.cache/ai-passport-tools}"
export IDF_TOOLS_PATH="$tool_root/espressif"
export IDF_PYTHON_ENV_PATH="$IDF_TOOLS_PATH/python_env/idf5.5_py3.13_env"
export PATH="$IDF_PYTHON_ENV_PATH/bin:$PATH"
source "$tool_root/esp-idf-v5.5.4/export.sh" >/dev/null
xtensa_bins=("$IDF_TOOLS_PATH"/tools/xtensa-esp-elf/*/xtensa-esp-elf/bin)
export PATH="${xtensa_bins[0]}:$PATH"
cd "$root"
idf.py reconfigure >/dev/null
ninja -C build -j8
python3 - <<'PY'
from pathlib import Path
import hashlib
b = Path('build/ask_tia.bin').read_bytes()
assert len(b) <= 0x1e2000, 'image too large for a 1984 KiB launcher slot (56 KiB cover reserve)'
assert b[12:14] == b'\x09\x00', 'wrong target chip'
assert b[80:112].split(b'\0')[0] == b'ask_tia', 'ESP app identity changed'
assert b[0x120:0x128] == b'AGSYS001', 'launcher descriptor missing'
assert b[0x130:0x150].split(b'\0')[0] == b'tidb.tia', 'launcher app identity changed'
assert b[0x1d0:0x1d8] == b'AGLCAP01', 'launcher capability descriptor missing'
print(f'build/ask_tia.bin: {len(b)} bytes; SHA-256 {hashlib.sha256(b).hexdigest()}')
PY
"$cover_python" assets/cover.py build/launcher-cover.bin >/dev/null
