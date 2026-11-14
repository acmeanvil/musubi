"""The design: what the user wants built, independent of KiCad's files.

    goals, requirements   what the circuit must do, in the user's words
    components            ref, library symbol, value, footprint
    nets                  named connections between pins ("R1.1", "U1.VCC")
    board                 outline, layers and rules for the PCB
    placements            where footprints go on the board

KiCad files are generated from this (musubi.kicad.schematic, musubi.kicad.pcb);
it is stored as `<project>/musubi/design.json`.
"""

from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from musubi.errors import MusubiError

Autonomy = Literal["advise", "propose", "act"]
_REF = re.compile(r"^#?[A-Za-z_]+[0-9]+$")


def new_uuid() -> str:
    return str(uuid.uuid4())


class Component(BaseModel):
    ref: str
    symbol: str  # library id, e.g. "Device:R"
    value: str = ""
    footprint: str = ""  # library id, e.g. "Resistor_SMD:R_0603_1608Metric"
    description: str = ""  # why it is there, for people and agents
    fields: dict[str, str] = Field(default_factory=dict)  # MPN, supplier, ...
    dnp: bool = False
    uuid: str = Field(default_factory=new_uuid)  # links the schematic symbol and footprint

    @field_validator("ref")
    @classmethod
    def _ref(cls, v: str) -> str:
        if not _REF.match(v):
            raise ValueError(f"'{v}' is not a reference designator like R1 or U3")
        return v

    @property
    def prefix(self) -> str:
        return re.sub(r"[0-9]+$", "", self.ref)


class Net(BaseModel):
    name: str
    pins: list[str] = Field(default_factory=list)  # "REF.PIN", pin by number or name
    net_class: str = "Default"


class NetClass(BaseModel):
    name: str
    track_width_mm: float = 0.25
    clearance_mm: float = 0.2
    via_diameter_mm: float = 0.6
    via_drill_mm: float = 0.3


class Board(BaseModel):
    width_mm: float = 50.0
    height_mm: float = 50.0
    layers: Literal[2, 4] = 2
    thickness_mm: float = 1.6
    origin_mm: tuple[float, float] = (100.0, 100.0)  # top-left corner on the page
    net_classes: list[NetClass] = Field(default_factory=lambda: [NetClass(name="Default")])
    keepout_margin_mm: float = 1.0  # parts stay this far inside the outline


class Placement(BaseModel):
    x: float  # mm, relative to the board's top-left corner
    y: float
    rotation: float = 0.0
    side: Literal["front", "back"] = "front"
    locked: bool = False  # auto placement leaves it alone


class AgentSettings(BaseModel):
    autonomy: Autonomy = "act"
    mcp: Literal["off", "local"] = "local"


class Design(BaseModel):
    name: str
    goals: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)  # constraints, standards, limits
    components: list[Component] = Field(default_factory=list)
    nets: list[Net] = Field(default_factory=list)
    no_connects: list[str] = Field(default_factory=list)  # pins left open on purpose
    board: Board = Field(default_factory=Board)
    placements: dict[str, Placement] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)  # decisions and open questions
    agent: AgentSettings = Field(default_factory=AgentSettings)
    sheet_uuid: str = Field(default_factory=new_uuid)
    version: int = 1

    # --- lookups -------------------------------------------------------------------

    def component(self, ref: str) -> Component:
        for c in self.components:
            if c.ref == ref:
                return c
        raise MusubiError(f"no component '{ref}'", code="not_found",
                          details={"components": [c.ref for c in self.components]})  # fmt: skip

    def net(self, name: str) -> Net | None:
        return next((n for n in self.nets if n.name == name), None)

    def net_of(self, pin: str) -> Net | None:
        return next((n for n in self.nets if pin in n.pins), None)

    def next_ref(self, prefix: str) -> str:
        used = {int(m.group(1)) for c in self.components
                if (m := re.fullmatch(re.escape(prefix) + r"([0-9]+)", c.ref))}  # fmt: skip
        k = 1
        while k in used:
            k += 1
        return f"{prefix}{k}"


def split_pin(pin: str) -> tuple[str, str]:
    ref, sep, key = pin.partition(".")
    if not sep or not ref or not key:
        raise MusubiError(f"'{pin}' is not a pin like 'R1.1' or 'U1.VCC'", code="bad_pin")
    return ref, key
