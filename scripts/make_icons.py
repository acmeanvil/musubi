"""Draw the plugin's icons (two linked rings: musubi means a tie or knot).

    python scripts/make_icons.py

Writes plugin/icons/*.png for the toolbar (light and dark themes, 24 and 48 px)
and plugin/icons/package.png (64 px) for KiCad's Plugin and Content Manager.
Standard library only, so it runs anywhere.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "plugin" / "icons"
SAMPLES = 4  # per axis, for anti-aliasing

Color = tuple[int, int, int]


def _png(path: Path, size: int, pixels: list[list[tuple[int, int, int, int]]]) -> None:
    raw = b"".join(b"\0" + bytes(c for px in row for c in px) for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))  # fmt: skip


R, W, GAP = 0.25, 0.085, 0.035  # ring radius, band width, gap at crossings
CENTERS = ((0.36, 0.5), (0.64, 0.5))


def _rings(u: float, v: float) -> int:
    """0 for empty, 1 for the left ring, 2 for the right ring (unit square coordinates).

    The right ring passes over the left one at the top crossing and under it at the
    bottom one, with a small gap around the ring on top, so the rings read as linked.
    """
    d = [abs(math.hypot(u - cx, v - cy) - R) for cx, cy in CENTERS]
    over = 2 if v < 0.5 else 1
    under = 3 - over
    if d[over - 1] <= W / 2:
        return over
    if d[under - 1] <= W / 2:
        return 0 if d[over - 1] <= W / 2 + GAP else under
    return 0


def _draw(size: int, ink: tuple[Color, Color], background: Color | None) -> list:
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    u = (x + (sx + 0.5) / SAMPLES) / size
                    v = (y + (sy + 0.5) / SAMPLES) / size
                    if background is not None:
                        u, v = 0.12 + u * 0.76, 0.12 + v * 0.76  # leave a margin on the tile
                    hit = _rings(u, v)
                    if hit:
                        c, a = ink[hit - 1], 1.0
                    elif background is not None and _in_tile(x + (sx + 0.5) / SAMPLES,
                                                             y + (sy + 0.5) / SAMPLES, size):
                        c, a = background, 1.0
                    else:
                        continue
                    acc = [acc[0] + c[0] * a, acc[1] + c[1] * a, acc[2] + c[2] * a, acc[3] + a]
            n = SAMPLES * SAMPLES
            alpha = acc[3] / n
            if alpha == 0:
                row.append((0, 0, 0, 0))
            else:
                row.append((round(acc[0] / acc[3]), round(acc[1] / acc[3]),
                            round(acc[2] / acc[3]), round(alpha * 255)))  # fmt: skip
        rows.append(row)
    return rows


def _in_tile(x: float, y: float, size: int) -> bool:
    """Inside a rounded square filling the image."""
    radius = size * 0.2
    cx = min(max(x, radius), size - radius)
    cy = min(max(y, radius), size - radius)
    return math.hypot(x - cx, y - cy) <= radius


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    light = ((0x1F, 0x5F, 0x8B), (0xC0, 0x39, 0x2B))  # blue and vermilion on light toolbars
    dark = ((0x6F, 0xB7, 0xE6), (0xF0, 0x7B, 0x6B))  # lighter tints on dark toolbars
    for size in (24, 48):
        _png(OUT / f"musubi-light-{size}.png", size, _draw(size, light, None))
        _png(OUT / f"musubi-dark-{size}.png", size, _draw(size, dark, None))
    white = ((0xFF, 0xFF, 0xFF), (0xFF, 0xE1, 0xD8))
    _png(OUT / "package.png", 64, _draw(64, white, (0x1F, 0x5F, 0x8B)))
    print(f"wrote icons to {OUT}")


if __name__ == "__main__":
    main()
