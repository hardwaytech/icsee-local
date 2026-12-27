#!/usr/bin/env python3
"""Draws the integration's icon, after the look of the iCSee app's own icon: a teal eye made of
rings, with a brown pupil, on a white tile. Where the app's eye has a white glint, this one has a
small sun: the cameras are solar ones. And in its pupil is a house: they are used at home, with no
cloud. Home Assistant (2026.3 or newer) shows brand/icon.png and brand/icon@2x.png of a custom
integration on Settings > Devices & services.

    python3 draw.py            writes icon.png (256 px) and icon@2x.png (512 px) next to it
    python3 draw.py 48 x.png   one size, to another file (to see how it reads when small)

Nothing of the app's artwork is copied: every shape here is drawn from the numbers below.
Standard library only: shapes are tested point by point, 16 points per pixel.
"""

import math
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
WHITE = (255, 255, 255)
PALE = (112, 202, 196)             # the eye, from the outside in
DEEP = (0, 168, 155)
TEAL = (52, 180, 176)
BROWN = (84, 56, 44)
SUN = (255, 184, 28)
SAMPLES = 4                        # per pixel, each way

EYE = (0.500, 0.515)
RINGS = ((0.405, PALE), (0.290, DEEP), (0.240, TEAL), (0.172, BROWN))     # how far each reaches, and its colour
SUN_AT, SUN_SIZE = (0.232, 0.232), 0.078
RAYS = (0.102, 0.142, 0.015)       # where a ray starts and ends, from the sun's middle, and half its width
SKY = 0.166                        # the white around the sun, which sets it off from the eye


def box(x, y, left, top, right, bottom, radius=0.0):
    """Whether (x, y) is in the rectangle with rounded corners."""
    cx, cy = (left + right) / 2, (top + bottom) / 2
    dx = abs(x - cx) - ((right - left) / 2 - radius)
    dy = abs(y - cy) - ((bottom - top) / 2 - radius)
    return math.hypot(max(dx, 0.0), max(dy, 0.0)) + min(max(dx, dy), 0.0) <= radius


def ray(x, y):
    """Whether (x, y) is on one of the sun's eight rays."""
    dx, dy = x - SUN_AT[0], y - SUN_AT[1]
    turn = math.pi / 4
    angle = round(math.atan2(dy, dx) / turn) * turn
    along = dx * math.cos(angle) + dy * math.sin(angle)
    across = abs(dy * math.cos(angle) - dx * math.sin(angle))
    return RAYS[0] <= along <= RAYS[1] and across <= RAYS[2]


def house(x, y):
    """Whether (x, y) is on the house in the pupil: a roof and walls, with a door cut out."""
    side = abs(x - EYE[0])
    top, eaves, floor = EYE[1] - 0.105, EYE[1] - 0.010, EYE[1] + 0.088
    if box(x, y, EYE[0] - 0.022, EYE[1] + 0.028, EYE[0] + 0.022, floor + 0.01):
        return False
    return (top <= y <= eaves and side <= 0.112 * (y - top) / (eaves - top)) or (eaves <= y <= floor and side <= 0.076)


def colour(x, y):
    """The colour at a point of the unit square, or None outside the tile. Later shapes
    cover earlier ones."""
    if not box(x, y, 0, 0, 1, 1, 0.22):
        return None
    paint = WHITE
    middle = math.hypot(x - EYE[0], y - EYE[1])
    for reach, shade in RINGS:
        if middle <= reach:
            paint = shade
    if house(x, y):
        paint = WHITE
    sun = math.hypot(x - SUN_AT[0], y - SUN_AT[1])
    if sun <= SKY:
        paint = WHITE
    if sun <= SUN_SIZE or ray(x, y):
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
