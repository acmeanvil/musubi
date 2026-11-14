"""Where KiCad is: its libraries, kicad-cli and its bundled Python (which has pcbnew).

Overrides, in order: MUSUBI_KICAD_DIR (an install root), the KiCad library variables
(KICAD10_SYMBOL_DIR, KICAD10_FOOTPRINT_DIR, and the 9.0 names), then the usual
install locations, newest version first.
"""

from __future__ import annotations

import os
import platform
import shutil
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from musubi.errors import MusubiError

VERSIONS = ("10.0", "9.0")


@dataclass(frozen=True)
class KiCadInstall:
    root: Path | None
    symbol_dirs: tuple[Path, ...]
    footprint_dirs: tuple[Path, ...]
    cli: Path | None
    python: Path | None  # KiCad's own interpreter, which can import pcbnew
    extra: dict = field(default_factory=dict)

    def require_cli(self) -> Path:
        if self.cli is None:
            raise MusubiError("kicad-cli was not found; set MUSUBI_KICAD_DIR to the KiCad "
                              "install folder", code="kicad_missing")  # fmt: skip
        return self.cli

    def require_python(self) -> Path:
        if self.python is None:
            raise MusubiError("KiCad's Python (with pcbnew) was not found; set "
                              "MUSUBI_KICAD_DIR", code="kicad_missing")  # fmt: skip
        return self.python


def _candidates() -> list[Path]:
    env = os.environ.get("MUSUBI_KICAD_DIR")
    out = [Path(env)] if env else []
    system = platform.system()
    if system == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("LOCALAPPDATA", "")):  # fmt: skip
            if base:
                out += [Path(base) / "KiCad" / v for v in VERSIONS]
                out += [Path(base) / "Programs" / "KiCad" / v for v in VERSIONS]
    elif system == "Darwin":
        out.append(Path("/Applications/KiCad/KiCad.app/Contents"))
    else:
        out += [Path("/usr"), Path("/usr/local")]
    return out


def _share(root: Path) -> Path:
    for sub in ("share/kicad", "SharedSupport"):
        if (root / sub).is_dir():
            return root / sub
    return root / "share" / "kicad"


def _env_dirs(kind: str) -> list[Path]:
    dirs = []
    for v in ("10", "9"):
        p = os.environ.get(f"KICAD{v}_{kind}_DIR")
        if p and Path(p).is_dir():
            dirs.append(Path(p))
    extra = os.environ.get(f"MUSUBI_{kind}_DIRS")  # extra libraries, os.pathsep separated
    if extra:
        dirs += [Path(p) for p in extra.split(os.pathsep) if p]
    return dirs


@cache
def find_kicad() -> KiCadInstall:
    root = next((c for c in _candidates() if c.is_dir() and (_share(c) / "symbols").is_dir()),
                None)  # fmt: skip
    symbol_dirs = _env_dirs("SYMBOL")
    footprint_dirs = _env_dirs("FOOTPRINT")
    cli = python = None
    if root is not None:
        share = _share(root)
        if not symbol_dirs:
            symbol_dirs = [share / "symbols"]
        if not footprint_dirs:
            footprint_dirs = [share / "footprints"]
        exe = ".exe" if platform.system() == "Windows" else ""
        for b in (root / "bin", root / "MacOS"):
            if (b / f"kicad-cli{exe}").is_file():
                cli = b / f"kicad-cli{exe}"
            if (b / f"python{exe}").is_file():
                python = b / f"python{exe}"
        if python is None and platform.system() == "Darwin":
            fw = root / "Frameworks/Python.framework/Versions/Current/bin/python3"
            python = fw if fw.is_file() else None
    if cli is None and shutil.which("kicad-cli"):
        cli = Path(shutil.which("kicad-cli"))
    if python is None and platform.system() == "Linux":
        python = Path(shutil.which("python3") or "python3")  # distro builds put pcbnew here
    return KiCadInstall(root, tuple(symbol_dirs), tuple(footprint_dirs), cli, python)
