"""Commands: every change to a design, as data an agent or the user can submit.

Each command validates against the libraries (symbols exist, pins exist) and applies
to a Design in place. A list of commands is applied all or none (Session.submit).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from musubi.design.model import Board, Component, Design, Net, Placement, split_pin
from musubi.errors import MusubiError
from musubi.kicad import library


class _Cmd(BaseModel):
    def apply(self, d: Design) -> str:  # returns a one-line description of the change
        raise NotImplementedError


class SetGoals(_Cmd):
    """Record what the design must do. `replace` swaps the lists instead of adding."""

    op: Literal["set_goals"] = "set_goals"
    goals: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    replace: bool = False

    def apply(self, d: Design) -> str:
        if self.replace:
            d.goals, d.requirements = list(self.goals), list(self.requirements)
        else:
            d.goals += [g for g in self.goals if g not in d.goals]
            d.requirements += [r for r in self.requirements if r not in d.requirements]
        return f"goals: {len(d.goals)}, requirements: {len(d.requirements)}"


def _check_footprint(symbol_id: str, footprint_id: str) -> None:
    if not footprint_id:
        return
    fp = library.footprint(footprint_id)
    sym = library.symbol(symbol_id)
    pads = fp.pad_numbers()
    missing = sorted({p.number for p in sym.pins if not p.hidden} - pads)
    if missing and pads:
        raise MusubiError(f"footprint {footprint_id} has no pads for pins {missing} of "
                          f"{symbol_id}", code="footprint_mismatch",
                          details={"pads": sorted(pads), "pins": missing})  # fmt: skip


class AddComponent(_Cmd):
    """Add a part. `ref` is chosen from the symbol's prefix when left out; `footprint`
    defaults to the symbol's own when it has one."""

    op: Literal["add_component"] = "add_component"
    symbol: str
    value: str = ""
    footprint: str = ""
    ref: str | None = None
    description: str = ""
    fields: dict[str, str] = Field(default_factory=dict)

    def apply(self, d: Design) -> str:
        sym = library.symbol(self.symbol)
        ref = self.ref or d.next_ref(sym.reference.rstrip("?") or "U")
        if any(c.ref == ref for c in d.components):
            raise MusubiError(f"'{ref}' is already used", code="duplicate")
        footprint = self.footprint or sym.footprint
        _check_footprint(self.symbol, footprint)
        d.components.append(Component(ref=ref, symbol=self.symbol,
                                      value=self.value or self.symbol.split(":")[1],
                                      footprint=footprint, description=self.description,
                                      fields=dict(self.fields)))  # fmt: skip
        return f"added {ref} ({self.symbol}{', ' + footprint if footprint else ''})"


class UpdateComponent(_Cmd):
    """Change a part's value, footprint, symbol, description, fields or DNP flag."""

    op: Literal["update_component"] = "update_component"
    ref: str
    value: str | None = None
    footprint: str | None = None
    symbol: str | None = None
    description: str | None = None
    fields: dict[str, str] | None = None
    dnp: bool | None = None
    new_ref: str | None = None

    def apply(self, d: Design) -> str:
        c = d.component(self.ref)
        if self.symbol is not None:
            library.symbol(self.symbol)
            c.symbol = self.symbol
        if self.footprint is not None:
            _check_footprint(c.symbol, self.footprint)
            c.footprint = self.footprint
        for name in ("value", "description", "dnp"):
            if getattr(self, name) is not None:
                setattr(c, name, getattr(self, name))
        if self.fields is not None:
            c.fields.update(self.fields)
        if self.new_ref and self.new_ref != c.ref:
            if any(o.ref == self.new_ref for o in d.components):
                raise MusubiError(f"'{self.new_ref}' is already used", code="duplicate")
            old = c.ref
            c.ref = Component(ref=self.new_ref, symbol=c.symbol).ref  # validates
            for n in d.nets:
                n.pins = [f"{c.ref}.{p.split('.', 1)[1]}" if p.startswith(old + ".") else p
                          for p in n.pins]  # fmt: skip
            d.no_connects = [f"{c.ref}.{p.split('.', 1)[1]}" if p.startswith(old + ".") else p
                             for p in d.no_connects]  # fmt: skip
            if old in d.placements:
                d.placements[c.ref] = d.placements.pop(old)
        return f"updated {c.ref}"


class RemoveComponent(_Cmd):
    """Remove a part and its connections and placement."""

    op: Literal["remove_component"] = "remove_component"
    ref: str

    def apply(self, d: Design) -> str:
        c = d.component(self.ref)
        d.components.remove(c)
        for n in d.nets:
            n.pins = [p for p in n.pins if not p.startswith(c.ref + ".")]
        d.nets = [n for n in d.nets if n.pins]
        d.no_connects = [p for p in d.no_connects if not p.startswith(c.ref + ".")]
        d.placements.pop(c.ref, None)
        return f"removed {c.ref}"


def resolve_pins(d: Design, pin: str) -> list[str]:
    """'U1.VCC' -> ['U1.8']: pins by number, or every pin carrying that name."""
    ref, key = split_pin(pin)
    c = d.component(ref)
    sym = library.symbol(c.symbol)
    found = sym.pin(key)
    if not found:
        raise MusubiError(f"{c.ref} ({c.symbol}) has no pin '{key}'", code="bad_pin",
                          details={"pins": [f"{p.number}:{p.name}" for p in sym.pins]})
    return sorted({f"{ref}.{p.number}" for p in found})


class Connect(_Cmd):
    """Join pins into the net `net` (created if new). A pin already on another net is
    moved, unless that would silently merge nets: then it is refused."""

    op: Literal["connect"] = "connect"
    net: str
    pins: list[str]
    net_class: str | None = None

    def apply(self, d: Design) -> str:
        pins = [p for spec in self.pins for p in resolve_pins(d, spec)]
        net = d.net(self.net)
        if net is None:
            if not pins:
                raise MusubiError(f"no net '{self.net}' yet: connect pins to create it",
                                  code="not_found")  # fmt: skip
            net = Net(name=self.net)
            d.nets.append(net)
        if self.net_class:
            if self.net_class not in {c.name for c in d.board.net_classes}:
                raise MusubiError(f"no net class '{self.net_class}'", code="not_found")
            net.net_class = self.net_class
        for p in pins:
            other = d.net_of(p)
            if other is not None and other is not net:
                raise MusubiError(f"{p} is already on net '{other.name}'; disconnect it first "
                                  "or connect to that net", code="conflict",
                                  details={"pin": p, "net": other.name})  # fmt: skip
            if p in d.no_connects:
                d.no_connects.remove(p)
            if p not in net.pins:
                net.pins.append(p)
        return f"net {net.name}: {', '.join(net.pins)}"


class Disconnect(_Cmd):
    """Take pins off their nets; with no pins, delete the net `net`."""

    op: Literal["disconnect"] = "disconnect"
    net: str | None = None
    pins: list[str] = Field(default_factory=list)

    def apply(self, d: Design) -> str:
        if not self.pins:
            net = d.net(self.net or "")
            if net is None:
                raise MusubiError(f"no net '{self.net}'", code="not_found")
            d.nets.remove(net)
            return f"deleted net {net.name}"
        pins = [p for spec in self.pins for p in resolve_pins(d, spec)]
        for n in d.nets:
            n.pins = [p for p in n.pins if p not in pins]
        d.nets = [n for n in d.nets if n.pins]
        return f"disconnected {', '.join(pins)}"


class MarkNoConnect(_Cmd):
    """Pins left open on purpose (they get a no-connect flag and pass ERC)."""

    op: Literal["mark_no_connect"] = "mark_no_connect"
    pins: list[str]

    def apply(self, d: Design) -> str:
        pins = [p for spec in self.pins for p in resolve_pins(d, spec)]
        for p in pins:
            if d.net_of(p) is not None:
                raise MusubiError(f"{p} is on net '{d.net_of(p).name}'", code="conflict")
            if p not in d.no_connects:
                d.no_connects.append(p)
        return f"no-connect: {', '.join(pins)}"


class SetBoard(_Cmd):
    """Board outline (mm), copper layers and net classes."""

    op: Literal["set_board"] = "set_board"
    width_mm: float | None = None
    height_mm: float | None = None
    layers: Literal[2, 4] | None = None
    thickness_mm: float | None = None
    net_classes: list[dict] | None = None

    def apply(self, d: Design) -> str:
        data = d.board.model_dump()
        for k in ("width_mm", "height_mm", "layers", "thickness_mm"):
            if getattr(self, k) is not None:
                data[k] = getattr(self, k)
        if self.net_classes is not None:
            data["net_classes"] = self.net_classes
            if not any(c.get("name") == "Default" for c in self.net_classes):
                data["net_classes"].insert(0, {"name": "Default"})
        d.board = Board.model_validate(data)
        return f"board {d.board.width_mm} x {d.board.height_mm} mm, {d.board.layers} layers"


class Place(_Cmd):
    """Put a footprint at x, y (mm from the board's top-left corner), rotated in degrees."""

    op: Literal["place"] = "place"
    ref: str
    x: float
    y: float
    rotation: float = 0.0
    side: Literal["front", "back"] = "front"
    locked: bool = False

    def apply(self, d: Design) -> str:
        d.component(self.ref)
        d.placements[self.ref] = Placement(x=self.x, y=self.y, rotation=self.rotation % 360,
                                           side=self.side, locked=self.locked)  # fmt: skip
        return f"placed {self.ref} at ({self.x}, {self.y}) {self.rotation % 360:g} deg"


class AddNote(_Cmd):
    """Record a decision, assumption or open question in the design."""

    op: Literal["add_note"] = "add_note"
    text: str

    def apply(self, d: Design) -> str:
        d.notes.append(self.text)
        return f"note: {self.text[:60]}"


Command = Annotated[
    SetGoals | AddComponent | UpdateComponent | RemoveComponent | Connect | Disconnect | MarkNoConnect | SetBoard | Place | AddNote,
    Field(discriminator="op"),
]  # fmt: skip
COMMANDS = TypeAdapter(list[Command])


def parse_commands(data: list[dict]) -> list[_Cmd]:
    return COMMANDS.validate_python(data)


def command_schema() -> dict:
    return COMMANDS.json_schema()
