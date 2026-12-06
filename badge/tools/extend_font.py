#!/usr/bin/env python3
"""Add Japanese to the badge font (main/tianyi/font.z): JIS X 0208 level-1 kanji, kana, the long-vowel mark and
Japanese punctuation that the simplified-Chinese set lacks, rendered from the same Noto Sans SC at 16 px.

    python3 tools/extend_font.py /path/to/NotoSansSC-Regular.ttf

font.z layout (see font_runtime.cc): zlib of [1-bit glyph bitmaps, 4-byte aligned][glyphs: 12 bytes each
(<IHBBbb + 2 pad): bitmap offset, advance in 1/16 px, box w/h, offset x/y][sparse: uint16 codepoint-176, sorted].
Glyph 0 is empty, 1..95 are ASCII 32..126, glyph 96+i is sparse[i]. Existing glyphs are kept byte for byte."""
import struct, sys, zlib
from pathlib import Path
from fontTools.ttLib import TTFont
from PIL import ImageFont

here = Path(__file__).resolve().parents[1] / "main/tianyi"
meta = dict(l.split()[1:3] for l in (here / "font_meta.h").read_text().splitlines() if l.startswith("#define"))
raw = zlib.decompress((here / "font.z").read_bytes())
assert len(raw) == int(meta["FONT_RAW_BYTES"])
goff, soff = int(meta["FONT_GLYPH_OFFSET"]), int(meta["FONT_SPARSE_OFFSET"])
nglyph = (soff - goff) // 12
sparse = list(struct.unpack_from(f"<{nglyph - 96}H", raw, soff))
glyphs = []   # (codepoint or None, bitmap bytes, adv, w, h, x, y)
for i in range(nglyph):
    off, adv, w, h, x, y = struct.unpack_from("<IHBBbb", raw, goff + i * 12)
    cp = None if i == 0 else (31 + i if i < 96 else sparse[i - 96] + 176)
    glyphs.append((cp, raw[off:off + (w * h + 7) // 8], adv, w, h, x, y))
have = {g[0] for g in glyphs}

def jis_level1():
    for row in range(16, 48):
        for cell in range(1, 95):
            try: yield bytes((0xA0 + row, 0xA0 + cell)).decode("euc_jp")
            except UnicodeDecodeError: pass

ttf = sys.argv[1]
cmap = TTFont(ttf, fontNumber=0).getBestCmap()
want = {ord(c) for c in jis_level1()} | set(range(0x3001, 0x3040)) | set(range(0x3041, 0x3097)) | set(range(0x30A1, 0x30FF))
want |= set(range(0xFF01, 0xFF5F)) | {0x2026, 0x301C}
new = sorted(cp for cp in want if cp not in have and cp in cmap and cp >= 176)
font = ImageFont.truetype(ttf, 16)
for cp in new:
    ch = chr(cp)
    mask, (left, top) = font.getmask2(ch, mode="L", anchor="ls")
    w, h = mask.size; px = list(mask); bits = bytearray((w * h + 7) // 8)
    for i, p in enumerate(px):
        if p >= 128: bits[i // 8] |= 0x80 >> (i % 8)   # same cut as the original 4-bit -> 1-bit pack (v >= 8)
    glyphs.append((cp, bytes(bits), round(font.getlength(ch) * 16), w, h, left, -top - h))
head, rest = glyphs[:96], sorted(glyphs[96:], key=lambda g: g[0])
bitmap, table = bytearray(), bytearray()
for cp, bits, adv, w, h, x, y in head + rest:
    table += struct.pack("<IHBBbbxx", len(bitmap), adv, w, h, x, y); bitmap += bits
while len(bitmap) % 4: bitmap.append(0)
out = bitmap + table + struct.pack(f"<{len(rest)}H", *(g[0] - 176 for g in rest))
(here / "font.z").write_bytes(zlib.compress(bytes(out), 9))
(here / "font_meta.h").write_text(
    f"#pragma once\n#define FONT_RAW_BYTES {len(out)}\n#define FONT_GLYPH_OFFSET {len(bitmap)}\n"
    f"#define FONT_SPARSE_OFFSET {len(bitmap) + len(table)}\n#define FONT_GLYPH_COUNT {len(head) + len(rest)}\n"
    f"#define FONT_SPARSE_COUNT {len(rest)}\n")
print(f"added {len(new)} glyphs -> {len(head) + len(rest)} glyphs, {len(out)} bytes raw, {(here / 'font.z').stat().st_size} compressed")
