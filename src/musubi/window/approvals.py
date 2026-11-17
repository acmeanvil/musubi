"""Which permission requests the window answers by itself, for every agent alike.

Three levels:

    ask            ask each time, except for the kinds of step allowed for this
                   conversation ("Always allow Bash", "Always allow edits")
    conversation   allow everything until the conversation ends (New, or another agent)
    always         allow everything in every conversation; saved in settings.json

A "kind of step" is a key the connector chooses: Claude Code's tool name (Bash, Edit,
...), or an ACP tool call's kind (edit, execute, ...).
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from musubi.window.catalog import Settings

MODES = ("ask", "conversation", "always")
KIND_LABELS = {"read": "reads", "edit": "edits", "delete": "deletions", "move": "moves",
               "search": "searches", "execute": "commands", "fetch": "web fetches",
               "think": "subagents"}  # fmt: skip


def label(key: str) -> str:
    return KIND_LABELS.get(key, key)


class Approvals:
    def __init__(self, settings: Settings, on_change: Callable[[], None] | None = None) -> None:
        self.settings = settings
        self.on_change = on_change or (lambda: None)
        self._lock = threading.Lock()
        self.allowed: set[str] = set()
        self.mode = "always" if settings.data.get("approvals") == "always" else "ask"

    def allows(self, key: str | None) -> bool:
        return self.mode != "ask" or (key is not None and key in self.allowed)

    def allow(self, key: str) -> None:
        with self._lock:
            self.allowed.add(key)
        self.on_change()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown approval mode {mode!r}")
        self.mode = mode
        saved = "always" if mode == "always" else "ask"
        if self.settings.data.get("approvals", "ask") != saved:
            self.settings.data["approvals"] = saved
            self.settings.save()
        self.on_change()

    def clear(self) -> None:
        with self._lock:
            self.allowed.clear()
        self.on_change()

    def new_conversation(self) -> None:
        """What lasts only for a conversation ends with it."""
        with self._lock:
            self.allowed.clear()
            if self.mode == "conversation":
                self.mode = "ask"
        self.on_change()

    def event(self) -> dict:
        return {"type": "approvals", "mode": self.mode,
                "allowed": sorted(label(k) for k in self.allowed)}  # fmt: skip
