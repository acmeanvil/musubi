"""Where a design lives on disk, next to the KiCad project.

    <project>/
      <name>.kicad_pro, <name>.kicad_sch, <name>.kicad_pcb   (generated or the user's)
      musubi/
        design.json      the design (musubi.design.model.Design)
        history.jsonl    every applied change: who, when, what, why
        proposals/       changes waiting for the user (autonomy "propose")
        generated.json   hashes of the files musubi wrote, to notice outside edits
        work/            scratch: netlists, DSN/SES files, reports
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from musubi.design.model import Design
from musubi.errors import MusubiError

DIR = "musubi"


class Store:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.dir = self.root / DIR

    # --- paths -----------------------------------------------------------------------

    @property
    def design_file(self) -> Path:
        return self.dir / "design.json"

    @property
    def work(self) -> Path:
        p = self.dir / "work"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def kicad_file(self, design: Design, ext: str) -> Path:
        return self.root / f"{design.name}.{ext}"

    # --- the design --------------------------------------------------------------------

    def exists(self) -> bool:
        return self.design_file.is_file()

    def load(self) -> Design:
        if not self.exists():
            raise MusubiError(f"no musubi design in {self.root}; run `musubi init`",
                              code="no_design")  # fmt: skip
        return Design.model_validate_json(self.design_file.read_text(encoding="utf-8"))

    def save(self, design: Design) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.design_file.with_suffix(".tmp")
        tmp.write_text(design.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, self.design_file)

    # --- history and proposals -----------------------------------------------------------

    def log(self, entry: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}
        with (self.dir / "history.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def history(self, last: int = 20) -> list[dict]:
        f = self.dir / "history.jsonl"
        if not f.is_file():
            return []
        lines = f.read_text(encoding="utf-8").splitlines()[-last:]
        return [json.loads(x) for x in lines if x.strip()]

    def proposals_dir(self) -> Path:
        p = self.dir / "proposals"
        p.mkdir(parents=True, exist_ok=True)
        return p

    # --- files musubi generates ------------------------------------------------------------

    def _generated(self) -> dict:
        f = self.dir / "generated.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}

    @staticmethod
    def _hash(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def check_writable(self, path: Path, overwrite: bool) -> None:
        """Refuse to replace a file someone else wrote or edited since musubi wrote it."""
        if not path.exists() or overwrite:
            return
        known = self._generated().get(path.name)
        if known != self._hash(path):
            raise MusubiError(f"{path.name} was changed outside musubi (or not made by it); "
                              "pass overwrite=true to replace it (a backup is kept)",
                              code="modified_outside", details={"file": str(path)})  # fmt: skip

    def write_generated(self, path: Path, text: str) -> None:
        if path.exists():
            backups = self.dir / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            (backups / f"{path.stem}-{stamp}{path.suffix}").write_bytes(path.read_bytes())
        path.write_text(text, encoding="utf-8", newline="\n")
        self.record_generated(path)

    def record_generated(self, path: Path) -> None:
        data = self._generated()
        data[path.name] = self._hash(path)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "generated.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
