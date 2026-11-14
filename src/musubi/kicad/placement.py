"""A first automatic placement: connected parts close together, connectors at edges.

Greedy: parts go in order of connectivity (the most connected first, then its
neighbours), each to the free spot on a grid nearest the parts it connects to.
Courtyards keep `clearance` apart and inside the board's keep-out margin; locked
placements stay where they are. Rotations are 0 or 90, whichever fits better.
It is a starting point for the agent and the user to refine, not an optimiser.
"""

from __future__ import annotations

import math
from collections import defaultdict

from musubi.design.model import Design
from musubi.errors import MusubiError
from musubi.kicad import library

CONNECTOR_PREFIXES = ("J", "P", "CN", "USB")


def _graph(d: Design) -> dict[str, dict[str, int]]:
    g: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for n in d.nets:
        refs = sorted({p.split(".", 1)[0] for p in n.pins})
        if len(refs) > 12:  # power nets join everything; they say little about locality
            continue
        for a in refs:
            for b in refs:
                if a != b:
                    g[a][b] += 1
    return g


def _order(d: Design, refs: list[str], g) -> list[str]:
    left = set(refs)
    out: list[str] = []
    while left:
        start = max(left, key=lambda r: (sum(g[r].values()), r))
        queue = [start]
        while queue:
            r = queue.pop(0)
            if r not in left:
                continue
            left.discard(r)
            out.append(r)
            queue += sorted((n for n in g[r] if n in left), key=lambda n: -g[r][n])
    return out


def _rotated(v: tuple[float, float], degrees: float) -> tuple[float, float]:
    """A footprint-local vector on the page, for KiCad's rotation (counter-clockwise as
    seen, with y pointing down)."""
    a = math.radians(degrees)
    x, y = v
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def _box(ref_size, x, y, rot):
    w, h = ref_size if rot % 180 == 0 else (ref_size[1], ref_size[0])
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def _overlaps(a, b, gap):
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def auto_place(d: Design, clearance: float = 0.5, step: float | None = None,
               only: list[str] | None = None) -> dict[str, dict]:  # fmt: skip
    """New placements for every unlocked part with a footprint (or just `only`)."""
    b = d.board
    m = b.keepout_margin_mm
    step = step or max(0.5, round(min(b.width_mm, b.height_mm) / 80, 1))
    sizes, centre_offset = {}, {}
    for c in d.components:
        if c.footprint:
            fp = library.footprint(c.footprint)
            x0, y0, x1, y1 = fp.courtyard
            sizes[c.ref] = (x1 - x0, y1 - y0)
            centre_offset[c.ref] = ((x0 + x1) / 2, (y0 + y1) / 2)
    fixed = {r: p for r, p in d.placements.items() if r in sizes and
             (p.locked or (only is not None and r not in only))}  # fmt: skip
    boxes = []
    pos: dict[str, tuple[float, float]] = {}
    for r, p in fixed.items():
        cx, cy = _rotated(centre_offset[r], p.rotation)
        boxes.append(_box(sizes[r], p.x + cx, p.y + cy, p.rotation))
        pos[r] = (p.x, p.y)
    todo = [r for r in sizes if r not in fixed]
    g = _graph(d)
    out: dict[str, dict] = {}
    xs = [m + step * i for i in range(int((b.width_mm - 2 * m) / step) + 1)]
    ys = [m + step * j for j in range(int((b.height_mm - 2 * m) / step) + 1)]
    for r in _order(d, todo, g):
        neighbours = [pos[n] for n in g[r] if n in pos]
        target = (sum(p[0] for p in neighbours) / len(neighbours),
                  sum(p[1] for p in neighbours) / len(neighbours)) if neighbours \
            else (b.width_mm / 2, b.height_mm / 2)  # fmt: skip
        connector = r.rstrip("0123456789") in CONNECTOR_PREFIXES
        best = None
        for rot in (0, 90):
            w, h = sizes[r] if rot == 0 else sizes[r][::-1]
            for x in xs:
                if x - w / 2 < m or x + w / 2 > b.width_mm - m:
                    continue
                for y in ys:
                    if y - h / 2 < m or y + h / 2 > b.height_mm - m:
                        continue
                    box = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
                    if any(_overlaps(box, o, clearance) for o in boxes):
                        continue
                    if connector:
                        edge = min(box[0], box[1], b.width_mm - box[2], b.height_mm - box[3])
                        score = edge * 10 + math.dist((x, y), target) * 0.1
                    else:
                        score = math.dist((x, y), target)
                    if best is None or score < best[0]:
                        best = (score, x, y, rot, box)
        if best is None:
            raise MusubiError(f"no room on the board for {r}; make the board larger or place "
                              "parts by hand", code="no_room",
                              details={"placed": sorted(out)})  # fmt: skip
        _, x, y, rot, box = best
        boxes.append(box)
        cx, cy = _rotated(centre_offset[r], rot)  # courtyard centre relative to the origin
        px, py = round(x - cx, 3), round(y - cy, 3)
        pos[r] = (px, py)
        out[r] = {"x": px, "y": py, "rotation": float(rot)}
    return out
