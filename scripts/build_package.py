"""Build the KiCad package: a zip for the Plugin and Content Manager's "Install from File".

    python scripts/build_package.py            writes dist/musubi-<version>-kicad.zip

The zip holds:

    metadata.json         the package description (KiCad's PCM v2 schema)
    plugins/              plugin.json, the actions, icons, requirements.txt, and
                          lib/musubi (musubi's own code, bundled; it isn't on PyPI)
    resources/icon.png    the icon shown in the Plugin and Content Manager

KiCad unpacks plugins/ into <Documents>/KiCad/<version>/3rdparty/plugins/<identifier>/,
creates a Python environment for it, and pip-installs requirements.txt (musubi's
third-party dependencies, taken from pyproject.toml: the core ones plus the kicad
and agent extras). The version, license, and links
come from pyproject.toml too.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"
SOURCE = REPO / "src" / "musubi"
SKIP = re.compile(r"(^|/)(__pycache__|\.pytest_cache)(/|$)|\.py[cod]$")
KICAD_SCHEMA = "pcm.v2.schema.json"


def project() -> dict:
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def requirements(proj: dict) -> list[str]:
    """What the plugin's environment needs: the core dependencies, the IPC bridge, and
    the built-in agent's Claude provider and key store."""
    extras = proj["optional-dependencies"]
    return [*proj["dependencies"], *extras["kicad"], *extras["agent"]]


def metadata(proj: dict) -> dict:
    plugin = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
    home = proj["urls"]["Homepage"]
    owner = home.rstrip("/").split("/")[-2]
    contact = {"name": owner, "contact": {"web": f"https://github.com/{owner}"}}
    return {
        "$schema": "https://go.kicad.org/pcm/schemas/v2",
        "name": "Musubi AI design agent",
        "description": "Lets an AI agent design the open project: schematic, PCB layout, "
                       "and routing, from an agent window beside KiCad.",
        "description_full": (
            "Musubi opens an agent window for the project open in KiCad. Pick an agent "
            "(Claude Code, Codex, Gemini CLI, any Agent Client Protocol agent, or Musubi's "
            "own agent on the Claude API or a local model) and describe what the board must "
            "do; the agent captures the requirements, picks parts from KiCad's libraries, "
            "wires the schematic, places and routes the board, and checks it with ERC and "
            "DRC, all through Musubi's MCP server.\n\n"
            "Needs the KiCad API (Preferences > Plugins > Enable KiCad API). Autorouting "
            "needs Freerouting. See the homepage for details."
        ),
        "identifier": plugin["identifier"],
        "type": "plugin",
        "author": contact,
        "maintainer": contact,
        "license": proj["license"],
        "resources": {"homepage": home, "issues": proj["urls"]["Issues"]},
        "tags": ["ai", "automation", "schematic", "pcb", "routing"],
        "versions": [{
            "version": proj["version"],
            "status": "testing",
            "kicad_version": "9.0",
            "runtime": "ipc",
            "platforms": ["windows", "macos", "linux"],
        }],
    }  # fmt: skip


def validate(meta: dict) -> None:
    """Check metadata.json against the schema shipped with KiCad, when both are around."""
    try:
        import jsonschema
    except ImportError:
        print("jsonschema is not installed; metadata.json was not validated", file=sys.stderr)
        return
    sys.path.insert(0, str(REPO / "src"))
    from musubi.kicad.paths import find_kicad

    root = find_kicad().root
    schema_file = root / "share" / "kicad" / "schemas" / KICAD_SCHEMA if root else None
    if schema_file is None or not schema_file.is_file():
        print(f"KiCad's {KICAD_SCHEMA} was not found; metadata.json was not validated",
              file=sys.stderr)  # fmt: skip
        return
    jsonschema.validate(meta, json.loads(schema_file.read_text(encoding="utf-8")))


def _files(folder: Path):
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_file() and not SKIP.search(rel):
            yield path, rel


def build(out_dir: Path) -> Path:
    proj = project()
    meta = metadata(proj)
    validate(meta)
    reqs = requirements(proj)
    checked_in = [line.strip() for line in
                  (PLUGIN / "requirements.txt").read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.startswith("#")]  # fmt: skip
    if checked_in != reqs:
        raise SystemExit(f"plugin/requirements.txt {checked_in} differs from pyproject.toml "
                         f"{reqs}; update it")  # fmt: skip
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"musubi-{proj['version']}-kicad.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("metadata.json", json.dumps(meta, indent=2) + "\n")
        for path, rel in _files(PLUGIN):
            if rel != "icons/package.png":
                z.write(path, f"plugins/{rel}")
        for path, rel in _files(SOURCE):
            z.write(path, f"plugins/lib/musubi/{rel}")
        z.write(PLUGIN / "icons" / "package.png", "resources/icon.png")
    return target


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=REPO / "dist")
    target = build(p.parse_args().out)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    size = target.stat().st_size
    print(f"wrote {target} ({size / 1024:.0f} KiB, sha256 {digest})")
    print("Install it in KiCad: Plugin and Content Manager > Install from File...")


if __name__ == "__main__":
    main()
