"""Draw photofootprint/icon.png (64 x 64): a camera point with its footprint wedge. Standard library only.

Usage: python3 scripts/make_icon.py
"""

import math
import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZE = 64
WEDGE = (46, 120, 190)      # footprint
EDGE = (25, 70, 120)
DOT = (230, 110, 30)        # camera


def pixel(x, y):
    """RGBA of the pixel centre (x + .5, y + .5), with 4x4 supersampling for smooth edges."""
    cx, cy = 32.0, 54.0
    acc = [0.0, 0.0, 0.0, 0.0]
    for i in range(4):
        for j in range(4):
            px, py = x + (i + 0.5) / 4, y + (j + 0.5) / 4
            dx, dy = px - cx, cy - py
            r, a = math.hypot(dx, dy), math.degrees(math.atan2(dx, dy))
            col = None
            if r <= 6.5:
                col = DOT
            elif r <= 8.0:
                col = (255, 255, 255)
            elif abs(a) <= 32 and r <= 50:
                col = EDGE if (abs(abs(a) - 32) * r * math.pi / 180 < 1.6 or r > 48) else WEDGE
            if col:
                for k in range(3):
                    acc[k] += col[k]
                acc[3] += 255
    n = 16.0
    alpha = acc[3] / n
    if alpha == 0:
        return (0, 0, 0, 0)
    return tuple(int(round(acc[k] / (acc[3] / 255))) for k in range(3)) + (int(round(alpha)),)


def png(width, height, rows):
    raw = b"".join(b"\x00" + bytes(v for p in row for v in p) for row in rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    rows = [[pixel(x, y) for x in range(SIZE)] for y in range(SIZE)]
    out = os.path.join(ROOT, "photofootprint", "icon.png")
    with open(out, "wb") as fh:
        fh.write(png(SIZE, SIZE, rows))
    print(out)


if __name__ == "__main__":
    main()
