"""KiCad action: stop the musubi MCP server (whichever project it is serving)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import run, setup, show, stop_server, whoami


def main() -> None:
    setup()
    from musubi.agent import server_port

    port = server_port()
    info = whoami(port)
    if info is None:
        show("Musubi", "No musubi server is running.")
        return
    if not stop_server(info, port):
        show("Musubi", f"Could not stop the musubi server (process {info['pid']}).")
        return
    (Path(info["project"]) / "musubi" / "server.json").unlink(missing_ok=True)
    show("Musubi", f"The musubi server for {info['project']} has stopped.")


if __name__ == "__main__":
    run(main)
