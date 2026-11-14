"""KiCad action: start musubi's MCP server for the open project and say how to connect.

KiCad runs this in the plugin's virtual environment with KICAD_API_SOCKET and
KICAD_API_TOKEN set. The server runs as a separate, detached process so it outlives
this action. It listens on 127.0.0.1 at one fixed port for every project (47263, or
MUSUBI_PORT), so an MCP client registers it once; clicking in another project moves
the server to that project.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (
    environment,
    log,
    port_in_use,
    run,
    server_info,
    setup,
    show,
    stop_server,
    whoami,
)


def _python() -> str:
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")  # no console window on Windows
    return str(windowed if windowed.is_file() else exe)


def main() -> None:
    path = setup()
    log(f"musubi code from {path}")
    from musubi.design.session import init_project
    from musubi.design.store import Store
    from musubi.errors import MusubiError
    from musubi.kicad import ipc

    try:
        root = ipc.open_project()
    except MusubiError as exc:
        show("Musubi", exc.message)
        return
    log(f"project {root}")
    if not Store(root).exists():
        init_project(root)
    from musubi.agent import server_port

    port = server_port()
    info = server_info(root, port)
    switched = None
    if info is None:
        other = whoami(port)
        if other:  # another project's server holds the shared address: take it over
            log(f"stopping the server for {other['project']}")
            if not stop_server(other, port):
                show("Musubi", f"The musubi server for {other['project']} did not stop "
                     f"(process {other['pid']}); stop it and try again.")  # fmt: skip
                return
            switched = other["project"]
        elif port_in_use(port):
            show("Musubi", f"Another program is using port {port} on 127.0.0.1. Close it, or "
                 "set the MUSUBI_PORT environment variable to a free port and restart KiCad.")  # fmt: skip
            return
        server_log = Store(root).work / "server.log"
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        log(f"starting the server on port {port}; its log is {server_log}")
        with server_log.open("a", encoding="utf-8") as fh:
            subprocess.Popen([_python(), "-m", "musubi", "serve", str(root)], cwd=str(root),
                             env=environment(path), stdout=fh, stderr=fh,
                             stdin=subprocess.DEVNULL, creationflags=flags,
                             start_new_session=sys.platform != "win32")  # fmt: skip
        for _ in range(120):  # the first start can be slow (library index)
            time.sleep(0.25)
            info = server_info(root, port)
            if info:
                break
    log(f"server {info}")
    if info is None:
        show("Musubi", f"The server did not start; see {Store(root).work / 'server.log'}")
        return
    command = f"claude mcp add --transport http --scope user musubi {info['url']}"
    note = f"(Switched from {switched}.)\n\n" if switched else ""
    show("Musubi is ready",
         f"Project: {root}\nMCP server: {info['url']}\n\n{note}"
         "The address is the same for every project, so Claude Code only needs it once. "
         f"If you haven't added it yet:\n  {command}\n\n"
         "Then start claude and describe what you want to build.", copy=command)  # fmt: skip


if __name__ == "__main__":
    run(main)
