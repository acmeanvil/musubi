"""The one way a design changes: commands submitted by an actor.

The design's autonomy level decides what an agent's commands do:

    advise    refused: the agent may read and suggest in words only
    propose   kept as a proposal for the user to accept or reject
    act       applied

The user's own commands are always applied. A submission is all or none, and every
applied change is written to the history with who made it and why.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from musubi.design import checks
from musubi.design.commands import parse_commands
from musubi.design.model import Design
from musubi.design.store import Store
from musubi.errors import MusubiError


@dataclass(frozen=True)
class Actor:
    kind: Literal["user", "agent"]
    name: str
    model: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "name": self.name, **({"model": self.model} if self.model else {})}


USER = Actor("user", "user")


def init_project(root: Path, name: str | None = None) -> Design:
    """Create a design in `root`, named after its .kicad_pro if there is one."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    store = Store(root)
    if store.exists():
        raise MusubiError(f"{root} already has a musubi design", code="exists")
    if name is None:
        pro = next(iter(sorted(root.glob("*.kicad_pro"))), None)
        name = pro.stem if pro else root.resolve().name
    design = Design(name=name)
    store.save(design)
    store.log({"actor": USER.to_dict(), "changes": [f"created design {name}"]})
    return design


class Session:
    def __init__(self, root: Path) -> None:
        self.store = Store(root)
        self.root = self.store.root

    @property
    def design(self) -> Design:
        return self.store.load()

    def _apply(self, design: Design, commands: list[dict]) -> tuple[Design, list[str]]:
        work = design.model_copy(deep=True)
        changes = []
        for k, cmd in enumerate(parse_commands(commands)):
            try:
                changes.append(cmd.apply(work))
            except MusubiError as exc:
                exc.details.setdefault("command_index", k)
                raise
        return work, changes

    def preview(self, commands: list[dict]) -> dict:
        _, changes = self._apply(self.design, commands)
        return {"would_change": changes}

    def submit(self, commands: list[dict], actor: Actor, rationale: str = "") -> dict:
        design = self.design
        if actor.kind == "agent" and design.agent.autonomy == "advise":
            raise MusubiError("this design is in advise mode: describe the change to the "
                              "user instead of making it", code="not_allowed")  # fmt: skip
        updated, changes = self._apply(design, commands)  # validates before anything is kept
        if actor.kind == "agent" and design.agent.autonomy == "propose":
            pid = uuid.uuid4().hex[:8]
            (self.store.proposals_dir() / f"{pid}.json").write_text(json.dumps(
                {"id": pid, "actor": actor.to_dict(), "rationale": rationale,
                 "commands": commands, "changes": changes}, indent=2), encoding="utf-8")  # fmt: skip
            return {"status": "proposed", "proposal": pid, "changes": changes}
        self.store.save(updated)
        self.store.log({"actor": actor.to_dict(), "rationale": rationale, "changes": changes,
                        "commands": commands})  # fmt: skip
        return {"status": "applied", "changes": changes, "problems": checks.problems(updated)}

    # --- proposals ---------------------------------------------------------------------------

    def proposals(self) -> list[dict]:
        return [json.loads(f.read_text(encoding="utf-8"))
                for f in sorted(self.store.proposals_dir().glob("*.json"))]  # fmt: skip

    def _proposal_file(self, pid: str) -> Path:
        f = self.store.proposals_dir() / f"{pid}.json"
        if not f.is_file():
            raise MusubiError(f"no proposal '{pid}'", code="not_found")
        return f

    def accept(self, pid: str, actor: Actor = USER) -> dict:
        if actor.kind != "user":
            raise MusubiError("only the user accepts proposals", code="not_allowed")
        f = self._proposal_file(pid)
        p = json.loads(f.read_text(encoding="utf-8"))
        out = self.submit(p["commands"], actor,
                          f"accepted proposal {pid} from {p['actor']['name']}: {p['rationale']}")
        f.unlink()
        return out

    def reject(self, pid: str, actor: Actor = USER) -> None:
        if actor.kind != "user":
            raise MusubiError("only the user rejects proposals", code="not_allowed")
        f = self._proposal_file(pid)
        self.store.log({"actor": actor.to_dict(), "changes": [f"rejected proposal {pid}"]})
        f.unlink()
