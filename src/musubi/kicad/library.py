"""KiCad's symbol and footprint libraries: search them, and read one part's details.

Library files are large (a single .kicad_sym can be tens of megabytes), so searching
uses a light index (names, descriptions, keywords) built by scanning text and kept in
the user cache, and reading a part parses only that part's block of its file.
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path

from musubi.errors import MusubiError
from musubi.kicad import sexpr
from musubi.kicad.paths import find_kicad
from musubi.kicad.sexpr import Sym, child, children, num, tag, value

INDEX_VERSION = 1
_TOP_SYMBOL = re.compile(r'^(?:\t|  )\(symbol "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_PROP = r'\(property "{}" "((?:[^"\\]|\\.)*)"'
_DESCR = re.compile(_PROP.format("Description"))
_KEYWORDS = re.compile(_PROP.format("ki_keywords"))
_FOOTPRINT = re.compile(_PROP.format("Footprint"))
_EXTENDS = re.compile(r'\(extends "((?:[^"\\]|\\.)*)"\)')
_POWER = re.compile(r"^\s*\(power[\s)]", re.MULTILINE)
_FP_DESCR = re.compile(r'\(descr "((?:[^"\\]|\\.)*)"\)')
_FP_TAGS = re.compile(r'\(tags "((?:[^"\\]|\\.)*)"\)')


def _cache_dir() -> Path:
    base = os.environ.get("MUSUBI_CACHE_DIR") or os.environ.get("LOCALAPPDATA") or \
        os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")  # fmt: skip
    path = Path(base) / "musubi"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _unescape(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


# --- the index -------------------------------------------------------------------


@dataclass
class IndexEntry:
    lib_id: str
    description: str = ""
    keywords: str = ""
    footprint: str = ""  # a symbol's default footprint
    extends: str = ""
    power: bool = False


def _scan_symbol_lib(path: Path) -> list[IndexEntry]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lib = path.stem
    starts = list(_TOP_SYMBOL.finditer(text))
    out = []
    for k, m in enumerate(starts):
        block = text[m.start(): starts[k + 1].start() if k + 1 < len(starts) else len(text)]
        found = [_first(rx, block) for rx in (_DESCR, _KEYWORDS, _FOOTPRINT, _EXTENDS)]
        out.append(IndexEntry(f"{lib}:{_unescape(m.group(1))}", *found,
                              bool(_POWER.search(block[:400]))))  # fmt: skip
    return out


def _first(rx: re.Pattern, text: str) -> str:
    m = rx.search(text)
    return _unescape(m.group(1)) if m else ""


def _scan_footprint_lib(path: Path) -> list[IndexEntry]:
    out = []
    for f in sorted(path.glob("*.kicad_mod")):
        with f.open(encoding="utf-8", errors="replace") as fh:
            head = fh.read(3000)
        d, t = _FP_DESCR.search(head), _FP_TAGS.search(head)
        out.append(IndexEntry(f"{path.stem}:{f.stem}", _unescape(d.group(1)) if d else "",
                              _unescape(t.group(1)) if t else ""))  # fmt: skip
    return out


def _load_index(kind: str, sources: list[Path], scan) -> list[IndexEntry]:
    stamp = {str(p): p.stat().st_mtime for p in sources}
    cache_file = _cache_dir() / f"{kind}-index.json"
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == INDEX_VERSION and data.get("stamp") == stamp:
            return [IndexEntry(**e) for e in data["entries"]]
    except (OSError, ValueError, TypeError):
        pass
    entries = [e for p in sources for e in scan(p)]
    try:
        cache_file.write_text(json.dumps({"version": INDEX_VERSION, "stamp": stamp,
                                          "entries": [asdict(e) for e in entries]}),
                              encoding="utf-8")  # fmt: skip
    except OSError:
        pass
    return entries


@cache
def symbol_index() -> list[IndexEntry]:
    files = [f for d in find_kicad().symbol_dirs for f in sorted(d.glob("*.kicad_sym"))]
    return _load_index("symbol", files, _scan_symbol_lib)


@cache
def footprint_index() -> list[IndexEntry]:
    dirs = [p for d in find_kicad().footprint_dirs for p in sorted(d.glob("*.pretty"))]
    return _load_index("footprint", dirs, _scan_footprint_lib)


def _search(entries: list[IndexEntry], query: str, limit: int) -> list[IndexEntry]:
    words = [w for w in query.lower().split() if w]
    if not words:
        return []
    scored = []
    for e in entries:
        name = e.lib_id.lower()
        text = f"{name} {e.description.lower()} {e.keywords.lower()}"
        if not all(w in text for w in words):
            continue
        score = sum(3 if w in name.split(":")[-1] else 1 for w in words)
        score += 2 if name.split(":")[-1] == words[0] else 0
        scored.append((-score, len(name), e))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [e for _, _, e in scored[:limit]]


def search_symbols(query: str, limit: int = 20) -> list[IndexEntry]:
    return _search(symbol_index(), query, limit)


def search_footprints(query: str, limit: int = 20) -> list[IndexEntry]:
    return _search(footprint_index(), query, limit)


def _split(lib_id: str) -> tuple[str, str]:
    lib, sep, name = lib_id.partition(":")
    if not sep or not lib or not name:
        raise MusubiError(f"'{lib_id}' is not a library id like 'Device:R'",
                          code="bad_lib_id")  # fmt: skip
    return lib, name


# --- symbols -----------------------------------------------------------------------


@dataclass
class Pin:
    number: str
    name: str
    type: str  # input, output, bidirectional, passive, power_in, power_out, ...
    unit: int  # 0: shared by every unit
    x: float  # symbol coordinates (mm, y up), the connection point
    y: float
    angle: float  # direction from the connection point into the body
    length: float
    hidden: bool = False


@dataclass
class SymbolInfo:
    lib_id: str
    description: str
    reference: str  # prefix such as "R" or "U"
    footprint: str
    units: int
    power: bool
    pins: list[Pin]
    node: list = field(repr=False)  # flattened, named by lib_id, ready for lib_symbols

    def pin(self, key: str) -> list[Pin]:
        """Pins by number, or else by name (several when a name repeats, e.g. GND)."""
        by_number = [p for p in self.pins if p.number == key]
        return by_number or [p for p in self.pins if p.name == key and p.name not in ("", "~")]

    def summary(self) -> dict:
        return {"lib_id": self.lib_id, "description": self.description,
                "reference": self.reference, "footprint": self.footprint,
                "units": self.units, "power": self.power,
                "pins": [{"number": p.number, "name": p.name, "type": p.type, "unit": p.unit}
                         for p in self.pins]}  # fmt: skip


def _symbol_block(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    starts = list(_TOP_SYMBOL.finditer(text))
    for k, m in enumerate(starts):
        if _unescape(m.group(1)) == name:
            end = starts[k + 1].start() if k + 1 < len(starts) else len(text)
            return text[m.start():end]
    raise MusubiError(f"no symbol '{name}' in {path.name}", code="not_found")


def _symbol_file(lib: str) -> Path:
    for d in find_kicad().symbol_dirs:
        f = d / f"{lib}.kicad_sym"
        if f.is_file():
            return f
    raise MusubiError(f"no symbol library '{lib}'", code="not_found",
                      details={"searched": [str(d) for d in find_kicad().symbol_dirs]})


def _parse_block(block: str) -> list:
    # The block runs to the next symbol; drop the library's closing paren if present.
    return sexpr.parse(block)


def _flatten(lib: str, node: list, depth: int = 0) -> list:
    """Resolve `(extends "Parent")`: the parent's drawing with the child's properties."""
    parent_name = value(node, "extends")
    if parent_name is None:
        return node
    if depth > 4:
        raise MusubiError("symbol inheritance is too deep", code="bad_library")
    parent = _flatten(lib, _parse_block(_symbol_block(_symbol_file(lib), str(parent_name))),
                      depth + 1)  # fmt: skip
    name = node[1]
    child_props = {p[1]: p for p in children(node, "property")}
    props = [child_props.pop(p[1], p) for p in children(parent, "property")]
    props += list(child_props.values())  # properties only the child has
    flags = [x for x in parent[2:] if isinstance(x, list) and tag(x) not in ("property", "symbol")]
    subs = []
    for item in children(parent, "symbol"):
        sub = copy.deepcopy(item)
        sub[1] = name + sub[1][len(parent[1]):]  # "Parent_1_1" -> "Child_1_1"
        subs.append(sub)
    return [Sym("symbol"), name, *flags, *props, *subs]


def _pins(node: list, name: str) -> tuple[list[Pin], int]:
    pins, units = [], 1
    for sub in children(node, "symbol"):
        m = re.fullmatch(re.escape(name) + r"_(\d+)_(\d+)", str(sub[1]))
        if not m:
            continue
        unit, style = int(m.group(1)), int(m.group(2))
        units = max(units, unit)
        if style > 1:  # De Morgan alternates repeat the pins
            continue
        for p in children(sub, "pin"):
            at = child(p, "at")
            hidden = Sym("hide") in p or value(p, "hide") == "yes"
            pins.append(Pin(str(value(p, "number", "")), str(value(p, "name", "")), str(p[1]),
                            unit, num(at[1]), num(at[2]), num(at[3]) if len(at) > 3 else 0.0,
                            num(value(p, "length", 2.54)), hidden))  # fmt: skip
    return pins, units


@cache
def symbol(lib_id: str) -> SymbolInfo:
    lib, name = _split(lib_id)
    node = _flatten(lib, _parse_block(_symbol_block(_symbol_file(lib), name)))
    pins, units = _pins(node, name)
    props = {p[1]: p[2] for p in children(node, "property")}
    flat = copy.deepcopy(node)
    flat[1] = lib_id
    flat = [x for x in flat if tag(x) != "extends"]
    return SymbolInfo(lib_id, props.get("Description", ""), props.get("Reference", "U"),
                      props.get("Footprint", ""), units, child(node, "power") is not None,
                      pins, flat)  # fmt: skip


# --- footprints --------------------------------------------------------------------


@dataclass
class Pad:
    number: str
    kind: str  # smd, thru_hole, np_thru_hole, connect
    x: float
    y: float
    angle: float
    width: float
    height: float


@dataclass
class FootprintInfo:
    lib_id: str
    description: str
    pads: list[Pad]
    courtyard: tuple[float, float, float, float]  # x0, y0, x1, y1 around the origin
    node: list = field(repr=False)

    @property
    def size(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.courtyard
        return x1 - x0, y1 - y0

    def pad_numbers(self) -> set[str]:
        return {p.number for p in self.pads if p.number}

    def summary(self) -> dict:
        w, h = self.size
        return {"lib_id": self.lib_id, "description": self.description,
                "size_mm": [round(w, 3), round(h, 3)],
                "pads": sorted(self.pad_numbers(), key=_natural)}  # fmt: skip


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def _footprint_file(lib: str, name: str) -> Path:
    for d in find_kicad().footprint_dirs:
        f = d / f"{lib}.pretty" / f"{name}.kicad_mod"
        if f.is_file():
            return f
    raise MusubiError(f"no footprint '{lib}:{name}'", code="not_found")


def _courtyard(node: list, pads: list[Pad]) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for item in node[1:]:
        if not isinstance(item, list) or value(item, "layer") not in ("F.CrtYd", "B.CrtYd"):
            continue
        for key in ("start", "end", "center", "mid"):
            c = child(item, key)
            if c is not None:
                xs.append(num(c[1]))
                ys.append(num(c[2]))
        pts = child(item, "pts")
        for xy in children(pts, "xy") if pts is not None else ():
            xs.append(num(xy[1]))
            ys.append(num(xy[2]))
    if xs:
        return min(xs), min(ys), max(xs), max(ys)
    if pads:
        return (min(p.x - p.width / 2 for p in pads) - 0.25,
                min(p.y - p.height / 2 for p in pads) - 0.25,
                max(p.x + p.width / 2 for p in pads) + 0.25,
                max(p.y + p.height / 2 for p in pads) + 0.25)  # fmt: skip
    return -1.0, -1.0, 1.0, 1.0


@cache
def footprint(lib_id: str) -> FootprintInfo:
    lib, name = _split(lib_id)
    node = sexpr.parse(_footprint_file(lib, name).read_text(encoding="utf-8"))
    pads = []
    for p in children(node, "pad"):
        at, size = child(p, "at"), child(p, "size")
        pads.append(Pad(str(p[1]), str(p[2]), num(at[1]), num(at[2]),
                        num(at[3]) if len(at) > 3 else 0.0,
                        num(size[1]) if size else 0.0, num(size[2]) if size else 0.0))  # fmt: skip
    return FootprintInfo(lib_id, str(value(node, "descr", "")), pads, _courtyard(node, pads),
                         node)  # fmt: skip
