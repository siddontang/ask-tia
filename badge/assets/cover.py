"""Build the Ask Tia launcher cover (Tia's face in a sky-blue ring with a speech bubble) as an ALCOVER1 blob.

Usage: python3 assets/cover.py [out.bin] [--png preview.png]

Launcher format (verified on the badge 2026-11-29): 64-byte header '<8sBBHHHII40s' = magic, ver 1,
fmt 1, width, height, 0, payload length, crc32(payload), app id; payload = RGB565 LITTLE-endian plane
+ A8 plane; the blob is padded with 0xFF to 0xE000 (56 KiB) and sits at the end of the app's slot.
"""
import struct, sys, zlib
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
E = 132
SLOT = 0xE000
APP_ID = b"tidb.tia"   # must match main/tianyi/launcher_descriptor.c


def render():
    master = Image.open(ROOT / "assets/tia-master.png").convert("RGBA")
    S = E * 4
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(bg)
    d.ellipse((0, 0, S - 1, S - 1), fill=(0x9D, 0xD6, 0xFF, 255))
    d.ellipse((14, 14, S - 15, S - 15), fill=(0x16, 0x26, 0x44, 255))
    face = master.crop((250, 0, 1010, 760)).resize((S - 40, S - 40), Image.Resampling.LANCZOS)
    inner = Image.new("L", (S, S), 0)
    ImageDraw.Draw(inner).ellipse((14, 14, S - 15, S - 15), fill=255)
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.alpha_composite(face, (20, 40))
    bg.paste(layer, (0, 0), Image.composite(layer.getchannel("A"), Image.new("L", (S, S), 0), inner))
    # Speech bubble, top right.
    bx, by, bw, bh = S - 200, 40, 150, 112
    d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=40, fill=(255, 255, 255, 255), outline=(0x9D, 0xD6, 0xFF, 255), width=8)
    d.polygon([(bx + 30, by + bh - 6), (bx + 8, by + bh + 40), (bx + 70, by + bh - 6)], fill=(255, 255, 255, 255))
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 92)
    except OSError:
        font = ImageFont.load_default()
    d.text((bx + bw / 2, by + bh / 2 + 2), "?", font=font, fill=(0x16, 0x26, 0x44, 255), anchor="mm")
    small = bg.resize((E, E), Image.Resampling.LANCZOS)
    return small


def encode(img):
    rgb, alpha = bytearray(), bytearray()
    for r, g, b, a in (img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()):
        rgb += struct.pack("<H", (r >> 3) << 11 | (g >> 2) << 5 | b >> 3)
        alpha.append(a)
    data = bytes(rgb + alpha)
    hdr = struct.pack("<8sBBHHHII40s", b"ALCOVER1", 1, 1, E, E, 0, len(data), zlib.crc32(data), APP_ID)
    blob = hdr + data
    assert len(blob) <= SLOT
    return blob.ljust(SLOT, b"\xff")


if __name__ == "__main__":
    args = sys.argv[1:]
    png = None
    if "--png" in args:
        i = args.index("--png"); png = args[i + 1]; del args[i:i + 2]
    out = Path(args[0]) if args else ROOT / "build/launcher-cover.bin"
    img = render()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(encode(img))
    if png:
        img.resize((E * 3, E * 3), Image.Resampling.NEAREST).save(png)
    print(out)
