#!/usr/bin/env python3
"""Draws the integration's icon: a small camera under the sun, on a tile the colour of an evening
sky. Home Assistant (2026.3 or newer) shows brand/icon.png and brand/icon@2x.png of a custom
integration on Settings > Devices & services.

    python3 draw.py            writes icon.png (256 px) and icon@2x.png (512 px) next to it
    python3 draw.py 48 x.png   one size, to another file (to see how it reads when small)

Nothing of the iCSee app's artwork is in it: every shape is drawn from the numbers below.
Standard library only: shapes are tested point by point, 16 points per pixel.
"""

import math
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
WHITE = (255, 255, 255)
SKY = (24, 84, 160)                # the tile
DUSK = (18, 66, 132)               # its darker lower part
SUN = (255, 196, 46)
GLASS = (20, 40, 72)               # the lens
SAMPLES = 4                        # per pixel, each way

SUN_AT, SUN_SIZE = (0.735, 0.265), 0.105
RAYS = (0.140, 0.190, 0.017)       # where a ray starts and ends, from the sun's middle, and half its width
LENS = (0.435, 0.560)


def box(x, y, left, top, right, bottom, radius=0.0):
    """Whether (x, y) is in the rectangle with rounded corners."""
    cx, cy = (left + right) / 2, (top + bottom) / 2
    dx = abs(x - cx) - ((right - left) / 2 - radius)
    dy = abs(y - cy) - ((bottom - top) / 2 - radius)
    return math.hypot(max(dx, 0.0), max(dy, 0.0)) + min(max(dx, dy), 0.0) <= radius


def mix(below, above, share):
    return tuple(round(a + (b - a) * share) for a, b in zip(below, above, strict=True))


def ray(x, y):
    """Whether (x, y) is on one of the sun's eight rays."""
    dx, dy = x - SUN_AT[0], y - SUN_AT[1]
    turn = math.pi / 4
    angle = round(math.atan2(dy, dx) / turn) * turn
    along = dx * math.cos(angle) + dy * math.sin(angle)
    across = abs(dy * math.cos(angle) - dx * math.sin(angle))
    return RAYS[0] <= along <= RAYS[1] and across <= RAYS[2]


def colour(x, y):
    """The colour at a point of the unit square, or None outside the tile. Later shapes
    cover earlier ones."""
    if not box(x, y, 0, 0, 1, 1, 0.22):
        return None
    paint = mix(SKY, DUSK, max(0.0, min(1.0, (y - 0.35) / 0.5)))
    if math.hypot(x - SUN_AT[0], y - SUN_AT[1]) <= SUN_SIZE or ray(x, y):
        paint = SUN
    # the camera: its foot, its body, and the lens
    if box(x, y, 0.395, 0.700, 0.475, 0.850, 0.0) or box(x, y, 0.300, 0.820, 0.570, 0.875, 0.027):
        paint = WHITE
    if box(x, y, 0.170, 0.410, 0.700, 0.710, 0.110):
        paint = WHITE
    middle = math.hypot(x - LENS[0], y - LENS[1])
    if middle <= 0.108:
        paint = GLASS
    if middle <= 0.052:
        paint = SKY
    if math.hypot(x - LENS[0] - 0.030, y - LENS[1] + 0.032) <= 0.018:
        paint = WHITE
    if math.hypot(x - 0.620, y - 0.485) <= 0.020:       # its little light
        paint = SUN
    return paint


def draw(size):
    """The picture as rows of RGBA bytes."""
    rows = []
    step = 1 / (size * SAMPLES)
    for py in range(size):
        row = bytearray()
        for px in range(size):
            r = g = b = hits = 0
            for sy in range(SAMPLES):
                y = (py * SAMPLES + sy + 0.5) * step
                for sx in range(SAMPLES):
                    paint = colour((px * SAMPLES + sx + 0.5) * step, y)
                    if paint:
                        r, g, b, hits = r + paint[0], g + paint[1], b + paint[2], hits + 1
            if hits:
                row += bytes((round(r / hits), round(g / hits), round(b / hits),
                              round(255 * hits / SAMPLES ** 2)))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return rows


def png(rows):
    size = len(rows)

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    raw = b"".join(b"\0" + row for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main(argv):
    wanted = [(int(argv[0]), argv[1])] if len(argv) == 2 else [
        (256, os.path.join(HERE, "icon.png")), (512, os.path.join(HERE, "icon@2x.png"))]
    for size, path in wanted:
        with open(path, "wb") as f:
            f.write(png(draw(size)))
        print(f"{path}: {size} x {size}")


if __name__ == "__main__":
    main(sys.argv[1:])
