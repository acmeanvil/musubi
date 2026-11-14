"""Write a design as a KiCad board (.kicad_pcb): outline, nets, and footprints with
their pads on the right nets, at the design's placements.

Footprints link to their schematic symbols (`path` = the symbol's uuid), so KiCad's
"Update PCB from Schematic" and DRC's schematic parity treat the two as one design.
Unplaced footprints are lined up to the right of the board, as KiCad does.
"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path

from musubi import __version__
from musubi.design.model import Design
from musubi.errors import MusubiError
from musubi.kicad import library
from musubi.kicad.sexpr import Sym, child, children, dumps, fmt, num, parse, tag, value

PCB_VERSION = "20241229"  # KiCad 9 format; KiCad 10 reads and upgrades it
_SKIP = {"version", "generator", "generator_version", "layer", "uuid", "tstamp", "at"}
_LAYERS_2 = [(0, "F.Cu", "signal"), (2, "B.Cu", "signal")]
_LAYERS_4 = [(0, "F.Cu", "signal"), (4, "In1.Cu", "signal"), (6, "In2.Cu", "signal"),
             (2, "B.Cu", "signal")]  # fmt: skip
_USER_LAYERS = [(9, "F.Adhes", "F.Adhesive"), (11, "B.Adhes", "B.Adhesive"),
                (13, "F.Paste", None), (15, "B.Paste", None), (5, "F.SilkS", "F.Silkscreen"),
                (7, "B.SilkS", "B.Silkscreen"), (1, "F.Mask", None), (3, "B.Mask", None),
                (17, "Dwgs.User", "User.Drawings"), (19, "Cmts.User", "User.Comments"),
                (21, "Eco1.User", "User.Eco1"), (23, "Eco2.User", "User.Eco2"),
                (25, "Edge.Cuts", None), (27, "Margin", None), (31, "F.CrtYd", "F.Courtyard"),
                (29, "B.CrtYd", "B.Courtyard"), (35, "F.Fab", None), (33, "B.Fab", None)]  # fmt: skip


def pcb_net_name(name: str) -> str:
    """Nets named by labels on the root sheet are '/NAME' in KiCad's netlist."""
    return name if name.startswith("/") else f"/{name}"


def _uuid(base: str, *parts) -> str:
    return str(uuid.uuid5(uuid.UUID(base), "/".join(map(str, parts))))


def _layers(n: int) -> list:
    out: list = [Sym("layers")]
    for num_, name, kind in _LAYERS_2 if n == 2 else _LAYERS_4:
        out.append([Sym(str(num_)), name, Sym(kind)])
    for num_, name, user in _USER_LAYERS:
        out.append([Sym(str(num_)), name, Sym("user"), *([user] if user else [])])
    return out


def _rotate_at(node: list, rot: float) -> None:
    """Pad and text angles in a board file include the footprint's rotation."""
    at = child(node, "at")
    if at is None or not rot:
        return
    angle = (num(at[3]) if len(at) > 3 else 0.0) + rot
    angle = angle % 360
    if len(at) > 3:
        at[3] = fmt(angle)
    else:
        at.append(fmt(angle))


def _renumber_uuids(node: list, base: str, counter: list[int]) -> None:
    for k, x in enumerate(node):
        if isinstance(x, list):
            if tag(x) in ("uuid", "tstamp"):
                counter[0] += 1
                node[k] = [Sym("uuid"), _uuid(base, "item", counter[0])]
            else:
                _renumber_uuids(x, base, counter)


def footprint_node(d: Design, ref: str, net_codes: dict[str, int], pos: tuple[float, float],
                   rot: float, sheetfile: str) -> list:  # fmt: skip
    c = d.component(ref)
    fp = library.footprint(c.footprint)
    lib_node = copy.deepcopy(fp.node)
    pin_net = {}
    for n in d.nets:
        for p in n.pins:
            r, number = p.split(".", 1)
            if r == ref:
                pin_net[number] = pcb_net_name(n.name)
    node: list = [Sym("footprint"), c.footprint, [Sym("layer"), "F.Cu"],
                  [Sym("uuid"), _uuid(c.uuid, "footprint")],
                  [Sym("at"), fmt(pos[0]), fmt(pos[1]), *([fmt(rot)] if rot else [])]]
    body = [x for x in lib_node[2:] if not (isinstance(x, list) and tag(x) in _SKIP)]
    last_prop = 0
    for k, item in enumerate(body):
        if not isinstance(item, list):
            continue
        t = tag(item)
        if t == "property":
            last_prop = k + 1
            if item[1] == "Reference":
                item[2] = c.ref
            elif item[1] == "Value":
                item[2] = c.value
            _rotate_at(item, rot)
        elif t == "fp_text":
            if len(item) > 2 and item[1] == Sym("reference"):
                item[2] = c.ref
            elif len(item) > 2 and item[1] == Sym("value"):
                item[2] = c.value
            _rotate_at(item, rot)
        elif t == "pad":
            _rotate_at(item, rot)
            item[:] = [x for x in item if not (isinstance(x, list) and tag(x) == "net")]
            net = pin_net.get(str(item[1]))
            if net is not None:
                item.append([Sym("net"), Sym(str(net_codes[net])), net])
    from musubi.kicad.schematic import symbol_fields

    have = {str(x[1]): x for x in body if isinstance(x, list) and tag(x) == "property"}
    extra = []
    for name, val in symbol_fields(c).items():
        if name in have:
            have[name][2] = val
        else:
            extra.append([Sym("property"), name, val, [Sym("at"), Sym("0"), Sym("0"),
                          *([fmt(rot)] if rot else [])], [Sym("layer"), "F.Fab"],
                          [Sym("hide"), Sym("yes")],
                          [Sym("effects"), [Sym("font"), [Sym("size"), Sym("1.27"), Sym("1.27")],
                                            [Sym("thickness"), Sym("0.15")]]]])  # fmt: skip
    body[last_prop:last_prop] = extra
    last_prop += len(extra)
    link = [[Sym("path"), f"/{c.uuid}"], [Sym("sheetname"), "/"], [Sym("sheetfile"), sheetfile]]
    if c.dnp:
        attr = next((x for x in body if isinstance(x, list) and tag(x) == "attr"), None)
        if attr is None:
            link.append([Sym("attr"), Sym("dnp")])
        elif Sym("dnp") not in attr:
            attr.append(Sym("dnp"))
    node += body[:last_prop] + link + body[last_prop:]
    _renumber_uuids(node[4:], c.uuid, [0])
    return node


def _positions(d: Design) -> dict[str, tuple[float, float, float]]:
    ox, oy = d.board.origin_mm
    out = {}
    spare_x = ox + d.board.width_mm + 10.0
    spare_y = oy
    for c in d.components:
        if not c.footprint:
            continue
        pl = d.placements.get(c.ref)
        if pl is not None:
            if pl.side == "back":
                raise MusubiError(f"{c.ref}: back-side placement is not supported yet",
                                  code="not_supported")  # fmt: skip
            out[c.ref] = (ox + pl.x, oy + pl.y, pl.rotation)
        else:
            w, h = library.footprint(c.footprint).size
            out[c.ref] = (spare_x + w / 2, spare_y + h / 2, 0.0)
            spare_y += h + 2.0
            if spare_y > oy + max(d.board.height_mm, 60):
                spare_x, spare_y = spare_x + 15.0, oy
    return out


def build(d: Design, sheetfile: str) -> str:
    """The board file's text."""
    names = sorted({pcb_net_name(n.name) for n in d.nets})
    codes = {name: k + 1 for k, name in enumerate(names)}
    b = d.board
    root: list = [Sym("kicad_pcb"), [Sym("version"), Sym(PCB_VERSION)],
                  [Sym("generator"), "musubi"], [Sym("generator_version"), __version__],
                  [Sym("general"), [Sym("thickness"), fmt(b.thickness_mm)],
                   [Sym("legacy_teardrops"), Sym("no")]],
                  [Sym("paper"), "A4"], _layers(b.layers),
                  [Sym("setup"), [Sym("pad_to_mask_clearance"), Sym("0")],
                   [Sym("allow_soldermask_bridges_in_footprints"), Sym("no")]],
                  [Sym("net"), Sym("0"), ""]]  # fmt: skip
    for name in names:
        root.append([Sym("net"), Sym(str(codes[name])), name])
    for ref, (x, y, rot) in _positions(d).items():
        root.append(footprint_node(d, ref, codes, (x, y), rot, sheetfile))
    ox, oy = b.origin_mm
    root.append([Sym("gr_rect"), [Sym("start"), fmt(ox), fmt(oy)],
                 [Sym("end"), fmt(ox + b.width_mm), fmt(oy + b.height_mm)],
                 [Sym("stroke"), [Sym("width"), fmt(0.05)], [Sym("type"), Sym("default")]],
                 [Sym("fill"), Sym("no")], [Sym("layer"), "Edge.Cuts"],
                 [Sym("uuid"), _uuid(d.sheet_uuid, "outline")]])  # fmt: skip
    root.append([Sym("embedded_fonts"), Sym("no")])
    return dumps(root) + "\n"


def read_placements(path: Path, d: Design) -> dict[str, dict]:
    """Footprint positions in an existing board, relative to the design's board origin:
    picks up what the user moved in KiCad."""
    node = parse(path.read_text(encoding="utf-8"))
    ox, oy = d.board.origin_mm
    out = {}
    for fp in children(node, "footprint"):
        ref = next((str(p[2]) for p in children(fp, "property") if p[1] == "Reference"), None)
        if ref is None:
            ref = next((str(t[2]) for t in children(fp, "fp_text") if t[1] == Sym("reference")),
                       None)  # fmt: skip
        at = child(fp, "at")
        if ref is None or at is None:
            continue
        side = "back" if value(fp, "layer") == "B.Cu" else "front"
        out[ref] = {"x": round(num(at[1]) - ox, 4), "y": round(num(at[2]) - oy, 4),
                    "rotation": num(at[3]) if len(at) > 3 else 0.0, "side": side}  # fmt: skip
    return out


def project_json(d: Design, existing: dict | None = None) -> str:
    """The .kicad_pro, with the design's net classes and which nets use them."""
    data = existing or {"meta": {"filename": f"{d.name}.kicad_pro", "version": 3}}
    classes = []
    for nc in d.board.net_classes:
        classes.append({"name": nc.name, "clearance": nc.clearance_mm,
                        "track_width": nc.track_width_mm, "via_diameter": nc.via_diameter_mm,
                        "via_drill": nc.via_drill_mm, "priority": 2147483647
                        if nc.name == "Default" else 0})  # fmt: skip
    ns = data.setdefault("net_settings", {})
    ns["classes"] = classes
    ns.setdefault("meta", {"version": 4})
    ns["netclass_patterns"] = [{"netclass": n.net_class, "pattern": pcb_net_name(n.name)}
                               for n in d.nets if n.net_class != "Default"]  # fmt: skip
    return json.dumps(data, indent=2) + "\n"
