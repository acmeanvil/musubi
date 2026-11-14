"""From design to KiCad files and back: generate, check, place, route.

Each step reads the design, writes files next to it, and reports what happened.
Files musubi wrote are tracked (Store.check_writable), so a schematic or board the
user has edited in KiCad is not replaced without `overwrite`.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from musubi.design import checks
from musubi.design.session import Actor, Session
from musubi.design.store import Store
from musubi.errors import MusubiError
from musubi.kicad import board_tools, cli, pcb, placement, schematic


def _files(store: Store, design) -> dict[str, Path]:
    return {ext: store.kicad_file(design, ext) for ext in ("kicad_pro", "kicad_sch", "kicad_pcb")}


def stage(root: Path) -> dict:
    """Where the design is: which files exist and what is still missing."""
    s = Session(root)
    d = s.design
    f = _files(s.store, d)
    board_text = f["kicad_pcb"].read_text(encoding="utf-8") if f["kicad_pcb"].exists() else ""
    routed = "(segment" in board_text or "(arc" in board_text
    steps = {
        "goals": bool(d.goals),
        "components": bool(d.components),
        "nets": bool(d.nets),
        "schematic": f["kicad_sch"].exists(),
        "pcb": f["kicad_pcb"].exists(),
        "placed": bool(d.components) and all(c.ref in d.placements for c in d.components
                                             if c.footprint),
        "routed": routed,
    }
    nxt = next((k for k, v in steps.items() if not v), "verify")
    return {"steps": steps, "next": nxt, "files": {k: str(v) for k, v in f.items() if v.exists()}}


def write_project(store: Store, design, overwrite: bool = False) -> Path:
    pro = store.kicad_file(design, "kicad_pro")
    existing = None
    if pro.exists():
        try:
            existing = json.loads(pro.read_text(encoding="utf-8"))
        except ValueError:
            existing = None
    pro.write_text(pcb.project_json(design, existing), encoding="utf-8")
    return pro


def generate_schematic(root: Path, overwrite: bool = False, power_flags: bool = True) -> dict:
    s = Session(root)
    d = s.design
    problems = [p for p in checks.problems(d) if p["severity"] == "error"]
    if problems:
        raise MusubiError("fix the design's errors first", code="design_errors",
                          details={"problems": problems})  # fmt: skip
    f = _files(s.store, d)
    s.store.check_writable(f["kicad_sch"], overwrite)
    text = schematic.build(d, power_flags=power_flags)
    write_project(s.store, d)
    s.store.write_generated(f["kicad_sch"], text)
    out = {"schematic": str(f["kicad_sch"])}
    try:
        out["erc"] = cli.erc(f["kicad_sch"], s.store.work)
    except MusubiError as exc:  # no kicad-cli: the file is still written
        out["erc"] = exc.to_dict()
    return out


def generate_pcb(root: Path, overwrite: bool = False, normalize: bool = True) -> dict:
    s = Session(root)
    d = s.design
    f = _files(s.store, d)
    missing = [c.ref for c in d.components if not c.footprint and not c.ref.startswith("#")]
    if missing:
        raise MusubiError(f"parts without footprints: {', '.join(missing)}",
                          code="no_footprint", details={"refs": missing})  # fmt: skip
    s.store.check_writable(f["kicad_pcb"], overwrite)
    text = pcb.build(d, f["kicad_sch"].name)
    write_project(s.store, d)
    s.store.write_generated(f["kicad_pcb"], text)
    out: dict = {"pcb": str(f["kicad_pcb"]),
                 "unplaced": [c.ref for c in d.components
                              if c.footprint and c.ref not in d.placements]}  # fmt: skip
    if normalize:
        try:
            board_tools.pcbnew_task("normalize", f["kicad_pcb"])
            s.store.record_generated(f["kicad_pcb"])
            out["normalized"] = True
        except MusubiError as exc:
            out["normalized"] = exc.to_dict()
    return out


def auto_place(root: Path, actor: Actor, only: list[str] | None = None,
               clearance: float = 0.5) -> dict:  # fmt: skip
    s = Session(root)
    new = placement.auto_place(s.design, clearance=clearance, only=only)
    commands = [{"op": "place", "ref": r, **p} for r, p in new.items()]
    return s.submit(commands, actor, "automatic placement")


def sync_from_pcb(root: Path, actor: Actor) -> dict:
    """Take footprint positions from the board file into the design (after the user
    moved parts in KiCad)."""
    s = Session(root)
    d = s.design
    board = _files(s.store, d)["kicad_pcb"]
    if not board.exists():
        raise MusubiError("there is no board yet", code="not_found")
    found = pcb.read_placements(board, d)
    refs = {c.ref for c in d.components}
    commands = []
    for ref, p in found.items():
        old = d.placements.get(ref)
        if ref in refs and (old is None or (round(old.x, 3), round(old.y, 3), old.rotation)
                            != (round(p["x"], 3), round(p["y"], 3), p["rotation"])):
            commands.append({"op": "place", "ref": ref, **p,
                             "locked": bool(old and old.locked)})  # fmt: skip
    if not commands:
        return {"status": "unchanged", "changes": []}
    return s.submit(commands, actor, "positions read from the board file")


def run_erc(root: Path) -> dict:
    s = Session(root)
    sch = _files(s.store, s.design)["kicad_sch"]
    if not sch.exists():
        raise MusubiError("there is no schematic yet: generate it first", code="not_found")
    return cli.erc(sch, s.store.work)


def run_drc(root: Path) -> dict:
    s = Session(root)
    f = _files(s.store, s.design)
    if not f["kicad_pcb"].exists():
        raise MusubiError("there is no board yet: generate it first", code="not_found")
    return cli.drc(f["kicad_pcb"], s.store.work, schematic_parity=f["kicad_sch"].exists())


def autoroute(root: Path, passes: int = 100, ground_pour: str | None = None) -> dict:
    """Pour, route, and fill a copy of the board; replace the board only if all of it worked."""
    s = Session(root)
    board = _files(s.store, s.design)["kicad_pcb"]
    if not board.exists():
        raise MusubiError("there is no board yet: generate it first", code="not_found")
    s.store.check_writable(board, overwrite=False)
    scratch = s.store.work / "route"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    copy = scratch / board.name
    shutil.copyfile(board, copy)
    project = board.with_suffix(".kicad_pro")  # net classes and clearances live here
    if project.exists():
        shutil.copyfile(project, copy.with_suffix(".kicad_pro"))
    out: dict = {}
    if ground_pour:
        layer = "B.Cu"
        out["pour"] = board_tools.pcbnew_task("pour", copy, pcb.pcb_net_name(ground_pour), layer)
    out["route"] = board_tools.autoroute(copy, scratch, passes=passes)
    if ground_pour:
        board_tools.pcbnew_task("fill", copy)
    s.store.write_generated(board, copy.read_text(encoding="utf-8"))
    out["drc"] = cli.drc(board, s.store.work)
    return out


def export(root: Path, kind: str) -> dict:
    s = Session(root)
    f = _files(s.store, s.design)
    source = f["kicad_sch"] if kind in ("bom", "sch_pdf") else f["kicad_pcb"]
    if not source.exists():
        raise MusubiError(f"{source.name} does not exist yet", code="not_found")
    out_dir = s.store.root / "outputs"
    out_dir.mkdir(exist_ok=True)
    target = {"gerbers": out_dir / "gerbers", "drill": out_dir / "gerbers",
              "pos": out_dir / f"{s.design.name}-pos.csv", "step": out_dir / f"{s.design.name}.step",
              "pcb_pdf": out_dir / f"{s.design.name}-pcb.pdf",
              "sch_pdf": out_dir / f"{s.design.name}-schematic.pdf",
              "bom": out_dir / f"{s.design.name}-bom.csv"}.get(kind, out_dir / kind)  # fmt: skip
    return {"output": str(cli.export(kind, source, target))}
