"""Musubi: an AI design agent for KiCad.

The design intent (goals, components, nets, board, placement) lives in
`<project>/musubi/design.json`. Agents change it through commands
(musubi.design.session), and musubi turns it into KiCad files: a schematic,
a PCB with footprints and nets, and routes via an autorouter.
"""

__version__ = "0.1.0"
