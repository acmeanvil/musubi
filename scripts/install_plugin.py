"""Link (development) or copy (release) the plugin into KiCad's plugin folder.

    python scripts/install_plugin.py           link plugin/ so edits take effect at once
    python scripts/install_plugin.py --copy    copy plugin/ with musubi bundled in lib/
    python scripts/install_plugin.py --kicad 9.0

KiCad's IPC plugins live in <Documents>/KiCad/<version>/plugins/<identifier>/.
In development the link points at plugin/, whose actions find musubi in ../src.
Enable the API in KiCad: Preferences > Plugins > Enable KiCad API.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"


def plugins_dir(version: str) -> Path:
    if platform.system() == "Darwin":
        base = Path.home() / "Documents" / "KiCad" / version
    elif platform.system() == "Windows":
        base = Path(os.environ.get("USERPROFILE", Path.home())) / "Documents" / "KiCad" / version
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "kicad" / version
    return base / "plugins"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--kicad", default="10.0")
    p.add_argument("--copy", action="store_true")
    args = p.parse_args()
    ident = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))["identifier"]
    target = plugins_dir(args.kicad) / ident
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        try:
            os.rmdir(target)  # a junction (or an empty folder): removes only the link
        except OSError:
            if Path(os.path.realpath(target)) == PLUGIN.resolve():
                raise SystemExit(f"{target} links to this repository; remove the link by hand")
            shutil.rmtree(target)  # an earlier --copy install
    if args.copy:
        shutil.copytree(PLUGIN, target, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(REPO / "src" / "musubi", target / "lib" / "musubi",
                        ignore=shutil.ignore_patterns("__pycache__"))  # fmt: skip
        print(f"copied the plugin to {target}")
    elif platform.system() == "Windows":
        # A directory junction needs no admin rights, unlike a symlink.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(PLUGIN)], check=True)
        print(f"linked {target} -> {PLUGIN}")
    else:
        target.symlink_to(PLUGIN, target_is_directory=True)
        print(f"linked {target} -> {PLUGIN}")
    print("Restart KiCad (or Preferences > Plugins > Reload) and enable the KiCad API.")


if __name__ == "__main__":
    main()
