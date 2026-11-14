"""KiCad action: start musubi's MCP server for the open project and say how to connect.

KiCad runs this in the plugin's virtual environment with KICAD_API_SOCKET and
KICAD_API_TOKEN set. The server runs as a separate, detached process so it outlives
this action; it listens on 127.0.0.1 only and writes its URL to musubi/server.json.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import environment, server_info, setup, show


def _python() -> str:
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")  # no console window on Windows
    return str(windowed if windowed.is_file() else exe)


def main() -> None:
    path = setup()
    from musubi.design.session import init_project
    from musubi.design.store import Store
    from musubi.errors import MusubiError
    from musubi.kicad import ipc

    try:
        root = ipc.open_project()
    except MusubiError as exc:
        show("Musubi", exc.message)
        return
    if not Store(root).exists():
        init_project(root)
    info = server_info(root)
    if info is None:
        log = Store(root).work / "server.log"
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        with log.open("a", encoding="utf-8") as fh:
            subprocess.Popen([_python(), "-m", "musubi", "serve", str(root)], cwd=str(root),
                             env=environment(path), stdout=fh, stderr=fh,
                             stdin=subprocess.DEVNULL, creationflags=flags,
                             start_new_session=sys.platform != "win32")  # fmt: skip
        for _ in range(60):
            time.sleep(0.25)
            info = server_info(root)
            if info:
                break
    if info is None:
        show("Musubi", f"The server did not start; see {Store(root).work / 'server.log'}")
        return
    command = f"claude mcp add --transport http musubi {info['url']}"
    show("Musubi is ready",
         f"Project: {root}\nMCP server: {info['url']}\n\nConnect Claude Code with:\n  {command}\n\n"
         "Any MCP client that speaks streamable HTTP can use the same URL. "
         "Then describe what you want to build.", copy=command)  # fmt: skip


if __name__ == "__main__":
    main()
