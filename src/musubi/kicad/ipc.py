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


def open_project() -> Path:
    """The folder of the project open in KiCad."""
    k = _kicad()
    for _, doc in _documents(k):
        if doc.project.path:
            return Path(doc.project.path)
    raise MusubiError("no schematic or board is open in KiCad", code="not_found")


def reload_documents() -> dict:
    """Reload open schematics and boards from disk (discards their unsaved edits)."""
    k = _kicad()
    from kipy.board import Board
    from kipy.schematic import Schematic

    reloaded = []
    for name, doc in _documents(k):
        editor = Schematic(k._client, doc) if name == "schematic" else Board(k._client, doc)
        editor.revert()
        reloaded.append(name)
    return {"reloaded": reloaded}
