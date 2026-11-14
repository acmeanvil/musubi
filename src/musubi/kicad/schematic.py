"""Write a design as a KiCad schematic (.kicad_sch).

Every connected pin gets a short wire stub and a net label, so connectivity comes
from net names, not drawn wires: the schematic is correct by construction and stays
readable. Symbols are packed in rows (ICs first, then connectors, then passives) on
the smallest ISO page that holds them. Pins marked no-connect get a flag, and nets
whose power inputs have no driver get a PWR_FLAG so ERC passes.
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass

from musubi import __version__
from musubi.design.model import Component, Design
from musubi.errors import MusubiError
from musubi.kicad import library
from musubi.kicad.library import Pin, SymbolInfo
from musubi.kicad.sexpr import Sym, child, children, dumps, fmt, num, tag

SCH_VERSION = "20250114"  # KiCad 9 format; KiCad 10 reads and upgrades it
GRID = 2.54
STUB = 2.54
FONT = 1.27
PAPERS = [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594),
          ("A0", 1189, 841)]  # fmt: skip
MARGIN = 25.4
BOTTOM = 45.0  # keeps clear of the title block
GAP = 7.62
_ORDER = {"U": 0, "IC": 0, "Q": 1, "D": 2, "J": 3, "P": 3, "SW": 4, "Y": 5, "L": 6, "F": 6,
          "R": 7, "C": 8}  # fmt: skip


def _snap(v: float) -> float:
    return round(v / GRID) * GRID


def _uuid(base: str, *parts) -> str:
    return str(uuid.uuid5(uuid.UUID(base), "/".join(map(str, parts))))


def _effects(justify: str | None = None, hide: bool = False) -> list:
    e: list = [Sym("effects"), [Sym("font"), [Sym("size"), fmt(FONT), fmt(FONT)]]]
    if justify:
        e.append([Sym("justify"), *map(Sym, justify.split())])
    if hide:
        e.append([Sym("hide"), Sym("yes")])
    return e


def _outward(p: Pin) -> tuple[float, float]:
    """Unit vector from the pin's connection point away from the body, page coords."""
    a = math.radians(p.angle)
    return -round(math.cos(a)), round(math.sin(a))


@dataclass
class _Unit:
    comp: Component
    sym: SymbolInfo
    unit: int
    pins: list[Pin]
    box: tuple[float, float, float, float]  # around the symbol origin, page coords
    x: float = 0.0
    y: float = 0.0

    @property
    def uuid(self) -> str:
        return self.comp.uuid if self.unit == 1 else _uuid(self.comp.uuid, "unit", self.unit)


def _body_box(sym: SymbolInfo, unit: int, pins: list[Pin], labels: dict[str, int]):
    xs, ys = [0.0], [0.0]
    name = sym.lib_id.split(":")[1]
    for sub in children(sym.node, "symbol"):
        m = re.fullmatch(re.escape(name) + r"_(\d+)_(\d+)", str(sub[1]))
        if not m or int(m.group(1)) not in (0, unit) or int(m.group(2)) > 1:
            continue
        for g in sub[2:]:
            if not isinstance(g, list):
                continue
            for key in ("start", "end", "center", "mid"):
                c = child(g, key)
                if c is not None:
                    xs.append(num(c[1]))
                    ys.append(-num(c[2]))
            pts = child(g, "pts")
            for xy in children(pts, "xy") if pts is not None else ():
                xs.append(num(xy[1]))
                ys.append(-num(xy[2]))
    for p in pins:
        ox, oy = _outward(p)
        reach = STUB + labels.get(p.number, 0) * 0.9 + 2.0 if p.number in labels else 1.0
        xs.append(p.x + ox * reach)
        ys.append(-p.y + oy * reach)
    return min(xs) - 2.0, min(ys) - 3.0, max(xs) + 2.0, max(ys) + 3.0


def _units(d: Design, comps: list[Component]) -> list[_Unit]:
    net_of = {p: n.name for n in d.nets for p in n.pins}
    out = []
    for c in comps:
        sym = library.symbol(c.symbol)
        labels = {p.number: len(net_of[f"{c.ref}.{p.number}"]) for p in sym.pins
                  if f"{c.ref}.{p.number}" in net_of}  # fmt: skip
        for u in range(1, sym.units + 1):
            pins = [p for p in sym.pins if p.unit == u or (p.unit == 0 and u == 1)]
            out.append(_Unit(c, sym, u, pins, _body_box(sym, u, pins, labels)))
    return out


def _pack(units: list[_Unit], width: float) -> float:
    """Shelf packing from the top-left margin; returns the height used."""
    x, y, row_h = MARGIN, MARGIN, 0.0
    for u in units:
        x0, y0, x1, y1 = u.box
        w, h = x1 - x0, y1 - y0
        if x > MARGIN and x + w > MARGIN + width:
            x, y, row_h = MARGIN, y + row_h + GAP, 0.0
        u.x, u.y = _snap(x - x0), _snap(y - y0)
        x += w + GAP
        row_h = max(row_h, h)
    return y + row_h - MARGIN


def _sort_key(c: Component):
    num_part = re.search(r"(\d+)$", c.ref)
    return _ORDER.get(c.prefix.lstrip("#"), 9), c.prefix, int(num_part.group(1)) if num_part else 0


def _power_flags(d: Design) -> list[tuple[Component, str]]:
    """A PWR_FLAG for each net whose power inputs nothing drives, with that net's name."""
    flags = []
    for n in d.nets:
        kinds = set()
        for p in n.pins:
            ref, number = p.split(".", 1)
            sym = library.symbol(d.component(ref).symbol)
            kinds |= {x.type for x in sym.pins if x.number == number}
        if "power_in" in kinds and "power_out" not in kinds:
            flag = Component(ref=f"#FLG{len(flags) + 1:02d}", symbol="power:PWR_FLAG",
                             value="PWR_FLAG", uuid=_uuid(d.sheet_uuid, "flag", n.name))
            flags.append((flag, n.name))
    return flags


def symbol_fields(c: Component) -> dict[str, str]:
    """The fields a placed symbol carries besides Reference, Value and Footprint: the
    library's (Datasheet, Description, Sim.*) with the component's own on top. The board
    copies them onto footprints so schematic parity holds."""
    sym = library.symbol(c.symbol)
    out = {str(p[1]): str(p[2]) for p in children(sym.node, "property")
           if not str(p[1]).startswith("ki_") and p[1] not in ("Reference", "Value", "Footprint")}
    if c.description and not out.get("Description"):
        out["Description"] = c.description
    out.update(c.fields)
    return out


def _symbol_instance(d: Design, u: _Unit) -> list:
    c, sym = u.comp, u.sym
    props = {str(p[1]): p for p in children(sym.node, "property")}
    values = {"Reference": c.ref, "Value": c.value, "Footprint": c.footprint,
              **symbol_fields(c)}  # fmt: skip
    node: list = [Sym("symbol"), [Sym("lib_id"), sym.lib_id],
                  [Sym("at"), fmt(u.x), fmt(u.y), Sym("0")], [Sym("unit"), Sym(str(u.unit))],
                  [Sym("exclude_from_sim"), Sym("no")],
                  [Sym("in_bom"), Sym("no" if c.ref.startswith("#") else "yes")],
                  [Sym("on_board"), Sym("no" if c.ref.startswith("#") else "yes")],
                  [Sym("dnp"), Sym("yes" if c.dnp else "no")],
                  [Sym("uuid"), u.uuid]]  # fmt: skip
    seen = set()
    for name, lib_prop in props.items():
        if name.startswith("ki_"):
            continue
        at = child(lib_prop, "at")
        px, py = num(at[1]), num(at[2])
        rot = at[3] if len(at) > 3 else Sym("0")
        hide = child(child(lib_prop, "effects") or [], "hide") is not None or \
            child(lib_prop, "hide") is not None  # fmt: skip
        node.append([Sym("property"), name, values.get(name, lib_prop[2]),
                     [Sym("at"), fmt(u.x + px), fmt(u.y - py), rot], _effects(hide=hide)])
        seen.add(name)
    for name, val in values.items():
        if name not in seen:
            node.append([Sym("property"), name, val, [Sym("at"), fmt(u.x), fmt(u.y), Sym("0")],
                         _effects(hide=True)])  # fmt: skip
    for p in u.pins:
        node.append([Sym("pin"), p.number, [Sym("uuid"), _uuid(u.uuid, "pin", p.number)]])
    node.append([Sym("instances"), [Sym("project"), d.name,
                 [Sym("path"), f"/{d.sheet_uuid}", [Sym("reference"), c.ref],
                  [Sym("unit"), Sym(str(u.unit))]]]])  # fmt: skip
    return node


def _connections(d: Design, u: _Unit, net_of: dict[str, str], no_connects: set[str]) -> list:
    items = []
    for p in u.pins:
        key = f"{u.comp.ref}.{p.number}"
        ex, ey = u.x + p.x, u.y - p.y
        if key in no_connects:
            items.append([Sym("no_connect"), [Sym("at"), fmt(ex), fmt(ey)],
                          [Sym("uuid"), _uuid(u.uuid, "nc", p.number)]])  # fmt: skip
            continue
        net = net_of.get(key)
        if net is None or p.hidden:
            continue
        ox, oy = _outward(p)
        lx, ly = ex + ox * STUB, ey + oy * STUB
        items.append([Sym("wire"), [Sym("pts"), [Sym("xy"), fmt(ex), fmt(ey)],
                                    [Sym("xy"), fmt(lx), fmt(ly)]],
                      [Sym("stroke"), [Sym("width"), Sym("0")], [Sym("type"), Sym("default")]],
                      [Sym("uuid"), _uuid(u.uuid, "wire", p.number)]])  # fmt: skip
        angle, justify = {(1, 0): (0, "left bottom"), (-1, 0): (180, "right bottom"),
                          (0, -1): (90, "left bottom"), (0, 1): (270, "right bottom")}[(ox, oy)]
        items.append([Sym("label"), net, [Sym("at"), fmt(lx), fmt(ly), Sym(str(angle))],
                      _effects(justify), [Sym("uuid"), _uuid(u.uuid, "label", p.number)]])
    return items


def build(d: Design, power_flags: bool = True) -> str:
    """The schematic file's text."""
    if not d.components:
        raise MusubiError("the design has no components yet", code="empty")
    comps = sorted(d.components, key=_sort_key)
    pairs = _power_flags(d) if power_flags else []
    d = d.model_copy(deep=True)
    flags = [f for f, _ in pairs]
    for flag, net_name in pairs:  # each flag joins its net through its single pin
        d.components.append(flag)
        d.net(net_name).pins.append(f"{flag.ref}.1")
    units = _units(d, comps + flags)
    for paper, w, h in PAPERS:
        if _pack(units, w - 2 * MARGIN) <= h - MARGIN - BOTTOM:
            break
    net_of = {p: n.name for n in d.nets for p in n.pins}
    nc = set(d.no_connects)
    lib_symbols = [Sym("lib_symbols")]
    for lib_id in dict.fromkeys(u.sym.lib_id for u in units):
        lib_symbols.append(library.symbol(lib_id).node)
    root: list = [Sym("kicad_sch"), [Sym("version"), Sym(SCH_VERSION)],
                  [Sym("generator"), "musubi"], [Sym("generator_version"), __version__],
                  [Sym("uuid"), d.sheet_uuid], [Sym("paper"), paper],
                  [Sym("title_block"), [Sym("title"), d.name],
                   [Sym("comment"), Sym("1"), "Generated by musubi from musubi/design.json"]],
                  lib_symbols]  # fmt: skip
    for u in units:
        root += _connections(d, u, net_of, nc)
    for u in units:
        root.append(_symbol_instance(d, u))
    root.append([Sym("sheet_instances"), [Sym("path"), "/", [Sym("page"), "1"]]])
    root.append([Sym("embedded_fonts"), Sym("no")])
    return dumps(root) + "\n"


def placed_pins(text: str) -> dict[str, tuple[float, float]]:
    """For tests and checks: label name -> position, from a written schematic."""
    from musubi.kicad.sexpr import parse

    out = {}
    for item in parse(text)[1:]:
        if tag(item) == "label":
            at = child(item, "at")
            out.setdefault(item[1], (num(at[1]), num(at[2])))
    return out
