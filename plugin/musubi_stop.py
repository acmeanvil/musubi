"""KiCad action: stop the open project's musubi MCP server."""

from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import server_info, setup, show


def main() -> None:
    setup()
    from musubi.errors import MusubiError
    from musubi.kicad import ipc

    try:
        root = ipc.open_project()
    except MusubiError as exc:
        show("Musubi", exc.message)
        return
    info = server_info(root)
    if info is None:
        show("Musubi", "No musubi server is running for this project.")
        return
    try:
        os.kill(int(info["pid"]), signal.SIGTERM)
    except OSError as exc:
        show("Musubi", f"Could not stop process {info['pid']}: {exc}")
        return
    (root / "musubi" / "server.json").unlink(missing_ok=True)
    show("Musubi", "The musubi server has stopped.")


if __name__ == "__main__":
    main()
