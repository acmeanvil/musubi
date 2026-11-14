"""The bridge to a running KiCad through its IPC API (kicad-python / kipy).

Musubi writes KiCad files itself, so it works without KiCad open. When KiCad is
open (and the plugin launched musubi, which passes KICAD_API_SOCKET and
KICAD_API_TOKEN), this finds the open project and reloads its editors after
musubi rewrites their files.
"""

from __future__ import annotations

from pathlib import Path

from musubi.errors import MusubiError


def _kicad():
    try:
        from kipy import KiCad
    except ImportError as exc:
        raise MusubiError("the IPC bridge needs kicad-python: pip install kicad-python",
                          code="kipy_missing") from exc  # fmt: skip
    try:
        k = KiCad()
        k.ping()
    except Exception as exc:
        raise MusubiError("KiCad is not running, or its API is off (Preferences > Plugins > "
                          "Enable KiCad API)", code="kicad_not_running") from exc  # fmt: skip
    return k


def _documents(k):
    from kipy.proto.common.types import DocumentType

    out = []
    for kind, name in ((DocumentType.DOCTYPE_SCHEMATIC, "schematic"),
                       (DocumentType.DOCTYPE_PCB, "pcb")):  # fmt: skip
        try:
            out += [(name, doc) for doc in k.get_open_documents(kind)]
        except Exception:  # noqa: BLE001 - an editor that is not open has no documents
            pass
    return out


def _config_dir(k) -> Path | None:
    """KiCad's settings folder for the running version (where kicad.json lives)."""
    import os
    import sys

    if os.environ.get("KICAD_CONFIG_HOME"):
        base = Path(os.environ["KICAD_CONFIG_HOME"])
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home())) / "kicad"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Preferences" / "kicad"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad"
    try:
        major, minor = str(k.get_version()).split()[0].split(".")[:2]
    except Exception:  # noqa: BLE001 - an unexpected version string: take the newest folder
        found = sorted((d for d in base.glob("*.*") if (d / "kicad.json").is_file()),
                       key=lambda d: [int(x) for x in d.name.split(".") if x.isdigit()])  # fmt: skip
        return found[-1] if found else None
    return base / f"{major}.{minor}"


def _recent_projects(k) -> list[Path]:
    import json

    folder = _config_dir(k)
    try:
        data = json.loads((folder / "kicad.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    return [Path(p) for p in data.get("system", {}).get("file_history", [])]


def _project_for(k, filename: str) -> Path | None:
    """The folder holding an open document, when KiCad's API leaves the project out.

    KiCad 10.0 reports an open schematic's file name but an empty project. KiCad sets
    KIPRJMOD to the open project's folder in its own environment, which plugins
    inherit; failing that, the recent-projects list names the candidates.
    """
    import os

    candidates = []
    if os.environ.get("KIPRJMOD"):
        candidates.append(Path(os.environ["KIPRJMOD"]))
    candidates += [p.parent for p in _recent_projects(k)]
    for folder in candidates:
        if filename and (folder / Path(filename).name).is_file():
            return folder
    return None


def open_project() -> Path:
    """The folder of the project open in KiCad."""
    k = _kicad()
    names = []
    for _, doc in _documents(k):
        if doc.project.path:
            return Path(doc.project.path)
        names.append(doc.board_filename)  # the field holds the schematic's name too
    for name in names:
        found = _project_for(k, name)
        if found:
            return found
    if names:
        raise MusubiError(f"KiCad has {', '.join(names)} open, but musubi could not find its "
                          "folder; open the project from KiCad's project manager and retry",
                          code="not_found", details={"documents": names})  # fmt: skip
    raise MusubiError("no schematic or board is open in KiCad", code="not_found")


def reload_documents() -> dict:
    """Reload open schematics and boards from disk (discards their unsaved edits)."""
    k = _kicad()
    reloaded, skipped = [], {}
    for name, doc in _documents(k):
        try:
            if name == "schematic":
                from kipy.schematic import Schematic as Editor
            else:
                from kipy.board import Board as Editor
            Editor(k._client, doc).revert()
            reloaded.append(name)
        except Exception as exc:  # noqa: BLE001 - e.g. kipy 0.8's schematic module on KiCad 10
            skipped[name] = f"{type(exc).__name__}: {exc}"
    out: dict = {"reloaded": reloaded}
    if skipped:
        out["skipped"] = skipped
        out["note"] = "reload the skipped editors by hand (File > Revert)"
    return out
