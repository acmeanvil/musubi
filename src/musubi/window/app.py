"""The native window: the page in a WebView (Edge WebView2 on Windows, WebKit elsewhere).

    python -m musubi window --url URL [--title TITLE] [--icon PNG]

Links to other sites open in the browser. With no wx or no WebView, the page opens in
the default browser instead. On Windows a second start with the same title brings the
open window to the front instead of opening another.
"""

from __future__ import annotations

import sys
import webbrowser
from urllib.parse import urlparse

APP_ID = "org.musubi.agent"


def _focus_existing(title: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return False
    SW_RESTORE = 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def open_window(url: str, title: str = "Musubi", icon: str | None = None) -> None:
    if _focus_existing(title):
        return
    try:
        import wx
        import wx.html2
    except ImportError:
        webbrowser.open(url)
        return
    backends = [b for b in (getattr(wx.html2, "WebViewBackendEdge", None),
                            wx.html2.WebViewBackendDefault) if b is not None]  # fmt: skip
    backend = next((b for b in backends if wx.html2.WebView.IsBackendAvailable(b)), None)
    if backend is None:
        webbrowser.open(url)
        return
    if sys.platform == "win32":
        import ctypes

        # its own taskbar button and icon, not python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    origin = "{0.scheme}://{0.netloc}".format(urlparse(url))
    app = wx.App(False)
    frame = wx.Frame(None, title=title, size=wx.Size(820, 920))
    frame.SetMinSize(wx.Size(420, 360))
    frame.SetBackgroundColour(wx.Colour(15, 17, 21))
    if icon:
        frame.SetIcon(wx.Icon(icon, wx.BITMAP_TYPE_PNG))
    view = wx.html2.WebView.New(frame, url=url, backend=backend)

    def navigating(event) -> None:
        target = event.GetURL()
        if target.startswith((origin, "about:")):
            return
        event.Veto()
        webbrowser.open(target)

    def new_window(event) -> None:
        webbrowser.open(event.GetURL())

    view.Bind(wx.html2.EVT_WEBVIEW_NAVIGATING, navigating)
    view.Bind(wx.html2.EVT_WEBVIEW_NEWWINDOW, new_window)
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(view, 1, wx.EXPAND)
    frame.SetSizer(sizer)
    frame.Centre()
    frame.Show()
    frame.Raise()
    app.MainLoop()
