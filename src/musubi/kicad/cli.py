"""kicad-cli: electrical and design rule checks, netlists, exports.

Reports come back summarised (counts by type, the first violations) so an agent's
context holds what it needs to act on, not the whole report.
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path

from musubi.errors import MusubiError
from musubi.kicad.paths import find_kicad

MAX_LISTED = 30


def run(args: list[str], timeout: float = 300) -> subprocess.CompletedProcess:
    cli = find_kicad().require_cli()
    try:
        proc = subprocess.run([str(cli), *args], capture_output=True, text=True,
                              timeout=timeout, encoding="utf-8", errors="replace")  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise MusubiError(f"kicad-cli timed out: {' '.join(args[:3])}", code="timeout") from exc
    return proc


def _violation(v: dict) -> dict:
    items = [i.get("description", "") for i in v.get("items", [])]
    pos = v.get("items", [{}])[0].get("pos") if v.get("items") else None
    out = {"type": v.get("type"), "severity": v.get("severity"),
           "message": v.get("description"), "items": items[:4]}  # fmt: skip
    if pos:
        out["at_mm"] = [round(pos.get("x", 0), 2), round(pos.get("y", 0), 2)]
    return out


def _summary(violations: list[dict]) -> dict:
    by_sev = Counter(v.get("severity", "?") for v in violations)
    by_type = Counter(v.get("type", "?") for v in violations)
    ordered = sorted(violations, key=lambda v: {"error": 0, "warning": 1}.get(v.get("severity"), 2))
    return {"errors": by_sev.get("error", 0), "warnings": by_sev.get("warning", 0),
            "by_type": dict(by_type.most_common()),
            "violations": [_violation(v) for v in ordered[:MAX_LISTED]]}  # fmt: skip


def erc(schematic: Path, out_dir: Path) -> dict:
    report = out_dir / "erc.json"
    proc = run(["sch", "erc", "--format", "json", "--severity-all", "--units", "mm",
                "-o", str(report), str(schematic)])  # fmt: skip
    if not report.is_file():
        raise MusubiError(f"ERC did not run: {proc.stderr.strip() or proc.stdout.strip()}",
                          code="kicad_failed")  # fmt: skip
    data = json.loads(report.read_text(encoding="utf-8"))
    violations = [v for s in data.get("sheets", []) for v in s.get("violations", [])]
    return {"report": str(report), **_summary(violations)}


def drc(board: Path, out_dir: Path, schematic_parity: bool = True) -> dict:
    report = out_dir / "drc.json"
    args = ["pcb", "drc", "--format", "json", "--severity-all", "--units", "mm",
            "-o", str(report)]  # fmt: skip
    if schematic_parity:
        args.append("--schematic-parity")
    proc = run([*args, str(board)])
    if not report.is_file():
        raise MusubiError(f"DRC did not run: {proc.stderr.strip() or proc.stdout.strip()}",
                          code="kicad_failed")  # fmt: skip
    data = json.loads(report.read_text(encoding="utf-8"))
    out = {"report": str(report), **_summary(data.get("violations", []))}
    unconnected = data.get("unconnected_items", [])
    out["unconnected"] = len(unconnected)
    out["unconnected_examples"] = [_violation(v) for v in unconnected[:10]]
    parity = data.get("schematic_parity", [])
    out["parity_issues"] = len(parity)
    out["parity_examples"] = [_violation(v) for v in parity[:10]]
    return out


def netlist(schematic: Path, out: Path) -> Path:
    proc = run(["sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out),
                str(schematic)])  # fmt: skip
    if not out.is_file():
        raise MusubiError(f"netlist export failed: {proc.stderr.strip()}", code="kicad_failed")
    return out


def export(kind: str, source: Path, out: Path) -> Path:
    """Fabrication and review outputs: 'gerbers', 'drill', 'pos', 'bom', 'sch_pdf',
    'pcb_pdf', 'step'."""
    table = {
        "gerbers": ["pcb", "export", "gerbers", "-o", f"{out}/"],
        "drill": ["pcb", "export", "drill", "-o", f"{out}/"],
        "pos": ["pcb", "export", "pos", "--units", "mm", "-o", str(out)],
        "step": ["pcb", "export", "step", "-o", str(out)],
        "pcb_pdf": ["pcb", "export", "pdf", "--layers", "F.Cu,B.Cu,F.SilkS,Edge.Cuts",
                    "-o", str(out)],
        "sch_pdf": ["sch", "export", "pdf", "-o", str(out)],
        "bom": ["sch", "export", "bom", "-o", str(out)],
    }
    if kind not in table:
        raise MusubiError(f"no export '{kind}'", code="bad_argument",
                          details={"exports": sorted(table)})  # fmt: skip
    if kind in ("gerbers", "drill"):
        out.mkdir(parents=True, exist_ok=True)
    proc = run([*table[kind], str(source)])
    if proc.returncode != 0:
        raise MusubiError(f"{kind} export failed: {proc.stderr.strip()[:500]}",
                          code="kicad_failed")  # fmt: skip
    return out
