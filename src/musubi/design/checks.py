"""Problems with a design that can be found before KiCad's ERC and DRC run."""

from __future__ import annotations

from musubi.design.model import Design, split_pin
from musubi.errors import MusubiError
from musubi.kicad import library

MAX_LISTED = 25


def problems(d: Design) -> list[dict]:
    out: list[dict] = []

    def add(severity: str, code: str, message: str, **details) -> None:
        out.append({"severity": severity, "code": code, "message": message, **details})

    refs = {c.ref: c for c in d.components}
    connected = {p for n in d.nets for p in n.pins} | set(d.no_connects)
    open_pins: list[str] = []
    for c in d.components:
        try:
            sym = library.symbol(c.symbol)
        except MusubiError as exc:
            add("error", "bad_symbol", f"{c.ref}: {exc.message}", ref=c.ref)
            continue
        if not c.footprint and not sym.power:
            add("warning", "no_footprint", f"{c.ref} has no footprint", ref=c.ref)
        for p in sym.pins:
            key = f"{c.ref}.{p.number}"
            if key not in connected and not (p.hidden and p.type == "power_in"):
                open_pins.append(f"{key}({p.name})" if p.name not in ("", "~") else key)
    if open_pins:
        add("warning", "unconnected_pins",
            f"{len(open_pins)} pins are on no net and not marked no-connect",
            pins=open_pins[:MAX_LISTED])  # fmt: skip
    for n in d.nets:
        for p in n.pins:
            if split_pin(p)[0] not in refs:
                add("error", "dangling_pin", f"net {n.name} names {p}, which does not exist")
        if len(n.pins) == 1:
            add("warning", "single_pin_net", f"net {n.name} has only {n.pins[0]}", net=n.name)
    b = d.board
    for ref, pl in d.placements.items():
        if ref not in refs:
            add("warning", "stale_placement", f"placement for missing {ref}")
        elif not (0 <= pl.x <= b.width_mm and 0 <= pl.y <= b.height_mm):
            add("error", "off_board", f"{ref} at ({pl.x}, {pl.y}) is outside the board", ref=ref)
    unplaced = [c.ref for c in d.components if c.ref not in d.placements and c.footprint]
    if unplaced and d.placements:
        add("info", "unplaced", f"{len(unplaced)} parts are not placed", refs=unplaced[:MAX_LISTED])
    return out
