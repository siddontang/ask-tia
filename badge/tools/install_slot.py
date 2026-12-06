#!/usr/bin/env python3
"""Install Ask Tia into a free Sugarat launcher slot over USB.

    python3 tools/install_slot.py --port /dev/cu.usbmodem101 [--dry-run]

The Sugarat launcher installs apps only from platform download codes. This does what its installer
does, by hand: give the next free slot (app_01, ota_1) real space right after app_00, write the app
image and its launcher cover into it, then rewrite the partition table and the launcher's layout
journal (a checksummed copy of the table at 0xfe2000) to match. The launcher treats the flash as the
truth for which apps are installed and rebuilds its catalog from it at boot.

Re-running updates the app in place (the slot is reused when it already holds tidb.tia).
Take a full backup first: esptool read_flash 0x0 0x2000000 backup.bin.
Needs esptool: run it in a shell with ESP-IDF exported (esptool.py on PATH), or set ESPTOOL="python -m esptool".
"""
import argparse, hashlib, os, shutil, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# esptool from $ESPTOOL, else the one an exported ESP-IDF puts on PATH, else the esptool module of this Python
ESPTOOL = (os.environ["ESPTOOL"].split() if os.environ.get("ESPTOOL") else
           [shutil.which("esptool.py")] if shutil.which("esptool.py") else [sys.executable, "-m", "esptool"])
PT_ADDR, PT_SECTOR = 0x8000, 0x1000
JOURNAL_ADDR, JOURNAL_SIZE = 0xFE2000, 0x4000
COVER_BYTES = 0xE000
SLOT_BYTES = 0x1F0000          # same as app_00: 0x1E2000 image area + 56 KiB cover
APP_ID = b"tidb.tia"
TYPE_APP, SUB_OTA0 = 0x00, 0x10


def esptool(port, *args):
    subprocess.run(ESPTOOL + ["--port", port, "-b", "921600", *args], check=True, stdout=subprocess.DEVNULL)


def read(port, addr, size):
    with tempfile.NamedTemporaryFile() as f:
        esptool(port, "read_flash", hex(addr), hex(size), f.name)
        return Path(f.name).read_bytes()


def entries(table):
    out = []
    for i in range(0, 0xC00, 32):
        e = table[i:i + 32]
        if e[:2] != b"\xaa\x50":
            break
        _, ty, sub, off, size, label, flags = struct.unpack("<HBBII16sI", e)
        out.append(dict(ty=ty, sub=sub, off=off, size=size, label=label.rstrip(b"\0").decode(), flags=flags))
    return out


def pack(parts, sector):
    body = b"".join(struct.pack("<HBBII16sI", 0x50AA, p["ty"], p["sub"], p["off"], p["size"],
                                p["label"].encode(), p["flags"]) for p in parts)
    body += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(body).digest()
    return body + b"\xff" * (PT_SECTOR - len(body))


def journal(old, table):
    magic, ver, length = struct.unpack_from("<8sII", old)
    assert magic == b"ALPTJ001" and ver == 1 and length == PT_SECTOR, "unknown layout journal format"
    hdr = bytearray(old[:0x20])
    struct.pack_into("<I", hdr, 0x10, zlib.crc32(table))
    struct.pack_into("<I", hdr, 0x14, zlib.crc32(bytes(hdr[:0x14])))
    j = bytes(hdr) + table
    return j + b"\xff" * (JOURNAL_SIZE - len(j))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True)
    ap.add_argument("--image", default=ROOT / "build/ask_tia.bin", type=Path)
    ap.add_argument("--cover", default=ROOT / "build/launcher-cover.bin", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    image, cover = a.image.read_bytes(), a.cover.read_bytes()
    assert image[0x130:0x150].split(b"\0")[0] == APP_ID, "image is not tidb.tia"
    assert len(cover) == COVER_BYTES and cover[:8] == b"ALCOVER1" and cover[24:64].split(b"\0")[0] == APP_ID
    assert len(image) <= SLOT_BYTES - COVER_BYTES

    sector = read(a.port, PT_ADDR, PT_SECTOR)
    old_journal = read(a.port, JOURNAL_ADDR, JOURNAL_SIZE)
    assert old_journal[0x20:0x20 + PT_SECTOR] == sector, "layout journal does not match the partition table; stop"
    parts = entries(sector)
    assert pack(parts, sector) == sector, "partition table encoder does not round-trip; stop"
    slots = [p for p in parts if p["ty"] == TYPE_APP and SUB_OTA0 <= p["sub"] < SUB_OTA0 + 14]
    mine = None
    for p in slots:
        if p["size"]:
            desc = read(a.port, p["off"] + 0x120, 0x30)
            if desc[0x10:0x30].split(b"\0")[0] == APP_ID:
                mine = p
    if mine is None:
        mine = next((p for p in slots if not p["size"]), None)
        assert mine is not None, "no free launcher slot; remove an app with the launcher first"
        start = max(p["off"] + p["size"] for p in slots if p["size"])
        limit = min(p["off"] for p in parts if p["off"] >= start and (p["size"] or p not in slots))
        assert start % 0x10000 == 0 and start + SLOT_BYTES <= limit, f"no room: {start:#x}+{SLOT_BYTES:#x} > {limit:#x}"
        mine["off"], mine["size"] = start, SLOT_BYTES
        print(f"new slot {mine['label']} at {start:#x}, {SLOT_BYTES:#x} bytes")
    else:
        print(f"updating {mine['label']} at {mine['off']:#x}, {mine['size']:#x} bytes")
    # The cover sits at the end of the slot that is on the device, which may be smaller than SLOT_BYTES.
    assert mine["size"] >= COVER_BYTES and len(image) <= mine["size"] - COVER_BYTES, \
        f"image ({len(image):#x} bytes) does not fit {mine['label']} ({mine['size']:#x} bytes with a {COVER_BYTES:#x} cover)"
    table = pack(parts, sector)
    cover_at = mine["off"] + mine["size"] - COVER_BYTES
    if a.dry_run:
        for p in parts:
            print(f"  {p['label']:16} {p['ty']:#04x} {p['sub']:#04x} {p['off']:#09x} {p['size']:#09x}")
        print(f"image -> {mine['off']:#x}, cover -> {cover_at:#x}; table changed: {table != sector}")
        return
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "pt.bin").write_bytes(table)
        (d / "journal.bin").write_bytes(journal(old_journal, table))
        # Data first, then the journal, then the table: an interrupted run leaves the old layout intact.
        esptool(a.port, "write_flash", hex(mine["off"]), str(a.image), hex(cover_at), str(a.cover))
        if table != sector:
            esptool(a.port, "write_flash", hex(JOURNAL_ADDR), str(d / "journal.bin"))
            esptool(a.port, "write_flash", hex(PT_ADDR), str(d / "pt.bin"))
        esptool(a.port, "verify_flash", hex(mine["off"]), str(a.image), hex(cover_at), str(a.cover),
                hex(PT_ADDR), str(d / "pt.bin"), hex(JOURNAL_ADDR), str(d / "journal.bin"))
    print(f"installed {APP_ID.decode()} in {mine['label']} ({len(image)} bytes); the launcher lists it after a restart")


if __name__ == "__main__":
    sys.exit(main())
