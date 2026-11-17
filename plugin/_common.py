"""Shared by the plugin's actions: finding musubi, the project and its server."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


def musubi_path() -> Path:
    """The folder holding the `musubi` package: bundled next to the plugin in a release,
    or the repository's src/ when the plugin folder is linked from a checkout."""
    for candidate in (HERE / "lib", HERE.parent / "src"):
        if (candidate / "musubi" / "__init__.py").is_file():
            return candidate
    raise RuntimeError(f"musubi's code was not found next to {HERE}")


def setup() -> Path:
    path = musubi_path()
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    return path


def whoami(port: int) -> dict | None:
    """The musubi server on this port: {project, pid, url, version}, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/musubi", timeout=2) as r:
            info = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):  # nothing there, or not musubi (urllib errors are OSErrors)
        return None
    return info if isinstance(info, dict) and "project" in info else None


def port_in_use(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def server_info(root: Path, port: int) -> dict | None:
    """The musubi server for this project, if one is running on the port."""
    info = whoami(port)
    return info if info and same_path(info["project"], root) else None


def stop_server(info: dict, port: int, wait: float = 10) -> bool:
    """Stop a musubi server and wait for its port to be free."""
    try:
        os.kill(int(info["pid"]), signal.SIGTERM)  # TerminateProcess on Windows
    except OSError:
        pass  # already gone; the port check below decides
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not port_in_use(port):
            return True
        time.sleep(0.2)
    return False


def detached() -> dict:
    """Popen arguments for a process that outlives this action, with no console."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}



def _copy(text: str) -> bool:
    """Put text on the clipboard with the platform's own tool."""
    if sys.platform == "win32":
        command = ["clip.exe"]
    elif sys.platform == "darwin":
        command = ["pbcopy"]
    else:
        command = next((c for c in (["wl-copy"], ["xclip", "-selection", "clipboard"],
                                    ["xsel", "--clipboard", "--input"])
                        if shutil.which(c[0])), None)  # fmt: skip
        if command is None:
            return False
    try:
        subprocess.run(command, input=text, text=True, check=True, timeout=5,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _native_dialog(title: str, message: str) -> bool:
    """A message box without wx (KiCad's plugin environments don't include it)."""
    if sys.platform == "win32":
        import ctypes

        MB_ICONINFORMATION, MB_SETFOREGROUND, MB_TOPMOST = 0x40, 0x10000, 0x40000
        ctypes.windll.user32.MessageBoxW(None, message, title,
                                         MB_ICONINFORMATION | MB_SETFOREGROUND | MB_TOPMOST)
        return True
    if sys.platform == "darwin":
        script = ("on run argv\n display dialog (item 2 of argv) with title (item 1 of argv) "
                  'buttons {"OK"} default button 1\nend run')  # fmt: skip
        command = ["osascript", "-e", script, title, message]
    elif shutil.which("zenity"):
        command = ["zenity", "--info", "--no-markup", f"--title={title}", f"--text={message}"]
    elif shutil.which("kdialog"):
        command = ["kdialog", "--title", title, "--msgbox", message]
    else:
        return False
    try:
        subprocess.run(command, check=False)
    except OSError:
        return False
    return True


def _wx_dialog(title: str, message: str) -> bool:
    try:
        import wx
    except ImportError:
        return False
    app = wx.App.Get() or wx.App(False)
    wx.MessageBox(message, title, wx.OK | wx.ICON_INFORMATION)
    del app
    return True


def show(title: str, message: str, copy: str | None = None) -> None:
    """A message box in front of KiCad.

    On Windows the native box comes first: it can be made topmost, while a wx box from
    this background process may open behind KiCad's window. Elsewhere wx comes first.
    stdout is the last resort (KiCad keeps it out of sight).
    """
    log(f"show: {title}: {message.splitlines()[0] if message else ''}")
    if copy and _copy(copy):
        message += "\n\n(The command above is on the clipboard.)"
    order = (_native_dialog, _wx_dialog) if sys.platform == "win32" else (_wx_dialog, _native_dialog)
    if not any(dialog(title, message) for dialog in order):
        print(f"{title}\n{message}")


def environment(path: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(path), env.get("PYTHONPATH")]))
    return env


LOG = Path(tempfile.gettempdir()) / "musubi-plugin.log"


def log(message: str) -> None:
    """Note a step in LOG, so a click that shows nothing can still be traced."""
    try:
        if LOG.is_file() and LOG.stat().st_size > 1_000_000:
            LOG.unlink()
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{os.getpid()}] {message}\n")
    except OSError:
        return


def run(action) -> None:
    """Run an action, and show any crash instead of losing it (KiCad hides stdout)."""
    socket = "set" if os.environ.get("KICAD_API_SOCKET") else "NOT set"
    log(f"--- {Path(sys.argv[0]).name} with {sys.executable}; KiCad API socket {socket}")
    try:
        action()
        log("done")
    except BaseException as exc:
        import traceback

        log("failed:\n" + traceback.format_exc())
        if isinstance(exc, Exception):
            show("Musubi failed", f"{type(exc).__name__}: {exc}\n\nDetails: {LOG}")
        raise
