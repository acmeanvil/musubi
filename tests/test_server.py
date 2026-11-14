"""The HTTP server's fixed port, its /musubi identity, and the plugin's takeover."""

import socket
import subprocess
import sys
import time
from pathlib import Path

from musubi.design.session import init_project

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "plugin"))
import _common


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _serve(root: Path, port: int) -> subprocess.Popen:
    env = _common.environment(REPO / "src")
    env["MUSUBI_PORT"] = str(port)
    return subprocess.Popen([sys.executable, "-m", "musubi", "serve", str(root)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)  # fmt: skip


def _wait_for(root: Path, port: int) -> dict:
    for _ in range(120):
        info = _common.server_info(root, port)
        if info:
            return info
        time.sleep(0.25)
    raise AssertionError("the server did not come up")


def test_one_port_moves_between_projects(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for p in (a, b):
        p.mkdir()
        init_project(p, p.name)
    port = _free_port()
    first = _serve(a, port)
    try:
        info = _wait_for(a, port)
        assert info["url"] == f"http://127.0.0.1:{port}/mcp"
        assert _common.server_info(b, port) is None  # the port is a's, not b's

        second = _serve(b, port)  # the port is taken: this one must refuse, clearly
        _, err = second.communicate(timeout=60)
        assert second.returncode != 0 and b"port_in_use" in err

        assert _common.stop_server(_common.whoami(port), port)  # the plugin's takeover
        first.wait(timeout=10)
        third = _serve(b, port)
        try:
            assert _wait_for(b, port)["project"] == str(b.resolve())
        finally:
            _common.stop_server(_common.whoami(port), port)
            third.wait(timeout=10)
    finally:
        if first.poll() is None:
            first.kill()


def test_port_in_use_by_something_else():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        assert _common.port_in_use(port)
        assert _common.whoami(port) is None
