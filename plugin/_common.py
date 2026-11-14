"""Shared by the plugin's actions: finding musubi, the project and its server."""

from __future__ import annotations

import json
import os
import sys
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


def server_info(root: Path) -> dict | None:
    """The running server's {url, pid}, if it answers."""
    f = root / "musubi" / "server.json"
    if not f.is_file():
        return None
    try:
        info = json.loads(f.read_text(encoding="utf-8"))
        req = urllib.request.Request(info["url"], method="GET")
        try:
            urllib.request.urlopen(req, timeout=2)
        except urllib.error.HTTPError:
            pass  # any HTTP answer means it is up (GET without a session is refused)
        return info
    except (OSError, ValueError, KeyError):
        return None


def show(title: str, message: str, copy: str | None = None) -> None:
    """A message in KiCad's own toolkit when available, else on stdout."""
    try:
        import wx

        app = wx.App.Get() or wx.App(False)
        if copy and wx.TheClipboard.Open():
            wx.TheClipboard.SetData(wx.TextDataObject(copy))
            wx.TheClipboard.Close()
            message += "\n\n(The command above is on the clipboard.)"
        wx.MessageBox(message, title, wx.OK | wx.ICON_INFORMATION)
        del app
    except Exception:  # noqa: BLE001 - no GUI available: print instead
        print(f"{title}\n{message}")


def environment(path: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(path), env.get("PYTHONPATH")]))
    return env
