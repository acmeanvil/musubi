"""Skills: short how-tos an agent reads when a task needs one.

A skill is a Markdown file here with a header of `name` and `description` (one line:
when to read it), then the steps, the tools and the usual mistakes. Prompts list
only the names and descriptions; `skill_read` returns a body.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


def _parse(text: str) -> Skill:
    if not text.startswith("---\n"):
        raise ValueError("a skill starts with a --- header")
    head, _, body = text[4:].partition("\n---\n")
    fields = {}
    for line in head.splitlines():
        key, _, val = line.partition(":")
        fields[key.strip()] = val.strip()
    missing = [k for k in ("name", "description") if not fields.get(k)]
    if missing:
        raise ValueError(f"a skill's header needs {', '.join(missing)}")
    return Skill(fields["name"], fields["description"], body.strip() + "\n")


@cache
def skills() -> dict[str, Skill]:
    out = {}
    for item in sorted(files(__package__).iterdir(), key=lambda p: p.name):
        if item.name.endswith(".md"):
            s = _parse(item.read_text(encoding="utf-8"))
            out[s.name] = s
    return out


def catalog() -> str:
    return "\n".join(f"- {s.name}: {s.description}" for s in skills().values())


def read(name: str) -> str:
    found = skills().get(name)
    if found is None:
        raise KeyError(f"no skill '{name}'; the skills are: {', '.join(skills())}")
    return found.body
