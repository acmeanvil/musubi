"""What every connector has in common: emitting events and asking the user."""

from __future__ import annotations

import itertools
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from musubi.window import events as ev
from musubi.window.approvals import Approvals, label
from musubi.window.catalog import AgentSpec, Settings

log = logging.getLogger("musubi.window")

ALLOW_ONCE = {"id": "allow_once", "label": "Allow", "kind": "allow_once"}
REJECT = {"id": "reject_once", "label": "Reject", "kind": "reject_once"}

PROMPT = ("You are working in the KiCad project at {root} through musubi's MCP tools "
          "(the 'musubi' server). Start a design task with skills_list and outline, make "
          "every design change through musubi's tools rather than by editing KiCad files, "
          "and check results with run_erc and run_drc. Give values with units, and say what "
          "you assumed and what the user should decide next.")  # fmt: skip


class Connector:
    """One agent conversation. Subclasses implement start, prompt and the rest; all of
    them may be called from any thread, and they report back only through `emit`."""

    def __init__(self, spec: AgentSpec, root: Path, mcp_url: str, settings: Settings,
                 emit: Callable[[dict], None]) -> None:  # fmt: skip
        self.spec = spec
        self.root = Path(root)
        self.mcp_url = mcp_url
        self.settings = settings
        self._emit = emit
        self.busy = False
        self.closed = False
        # ask id -> (answered, answer holder, approval key, the agent's "allow" option id)
        self._asks: dict[str, tuple[threading.Event, list, str | None, str | None]] = {}
        self._ids = itertools.count(1)
        self.approvals = Approvals(settings)  # the hub hands over the conversation's own

    # --- what the hub calls -------------------------------------------------------------
    def start(self) -> None:
        raise NotImplementedError

    def prompt(self, text: str) -> None:
        raise NotImplementedError

    def cancel(self) -> None:
        self.withdraw_all()

    def set_option(self, option_id: str, value: str) -> None:
        pass

    def close(self) -> None:
        self.closed = True
        self.withdraw_all()

    def answer(self, ask_id: str, option_id: str | None) -> None:
        pending = self._asks.pop(ask_id, None)
        if pending:
            pending[1].append(option_id)
            pending[0].set()
            self.emit(ev.permission_done(ask_id))

    # --- for subclasses -----------------------------------------------------------------
    @property
    def agent(self) -> dict:
        return {"id": self.spec.id, "name": self.spec.name}

    def emit(self, event: dict) -> None:
        if not self.closed or event["type"] in ("status", "notice"):
            self._emit(event)

    def set_status(self, state: str, detail: str = "") -> None:
        self.busy = state == "busy"
        self.emit(ev.status(state, self.agent, detail))

    def new_ask_id(self) -> str:
        return f"ask-{next(self._ids)}"

    def ask(self, title: str, options: list[dict], ask_id: str | None = None,
            key: str | None = None, tool_id: str | None = None) -> str | None:  # fmt: skip
        """Get a permission answer: the agent's option id, or None when cancelled.

        `key` is the kind of step (a tool name or kind) for the window's approvals: if
        they allow it, the answer is "allow" at once and the tool card says so; if not,
        the prompt also offers "Always allow <key>" and "Allow all in this conversation".
        Asking blocks the calling thread, so call it from a worker, never a reader loop.
        """
        allow = next((o for o in options if o.get("kind") == "allow_once"),
                     next((o for o in options if o.get("kind") == "allow_always"), None))  # fmt: skip
        if allow and self.approvals.allows(key):
            self._auto_approved(tool_id, title)
            return allow["id"]
        shown = list(options)
        if allow:
            if key and not any(o.get("kind") == "allow_always" for o in options):
                at = shown.index(allow) + 1
                shown.insert(at, {"id": "_always", "label": f"Always allow {label(key)}",
                                  "kind": "allow_always"})  # fmt: skip
            shown.append({"id": "_all", "label": "Allow all in this conversation",
                          "kind": "allow_all"})  # fmt: skip
        ask_id = ask_id or self.new_ask_id()
        done, answer = threading.Event(), []
        self._asks[ask_id] = (done, answer, key, allow["id"] if allow else None)
        self.emit(ev.permission(ask_id, title, shown))
        done.wait()
        choice = answer[0] if answer else None
        if choice == "_all":
            self.approvals.set_mode("conversation")
            return allow["id"]
        chosen = next((o for o in options if o["id"] == choice), None)
        if key and (choice == "_always" or (chosen and chosen.get("kind") == "allow_always")):
            self.approvals.allow(key)
        return allow["id"] if choice == "_always" else choice

    def reconsider(self) -> None:
        """Answer the open prompts that the approvals now allow."""
        for ask_id, (_, _, key, allow) in list(self._asks.items()):
            if allow and self.approvals.allows(key):
                self.answer(ask_id, allow)

    def _auto_approved(self, tool_id: str | None, title: str) -> None:
        if tool_id:
            self.emit(ev.tool(tool_id, approved="auto"))
        else:
            self.emit(ev.notice(f"Allowed automatically: {title}"))

    def withdraw(self, ask_id: str) -> None:
        self.answer(ask_id, None)

    def withdraw_all(self) -> None:
        for ask_id in list(self._asks):
            self.withdraw(ask_id)

    def system_prompt(self) -> str:
        return PROMPT.format(root=self.root)


def child_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for an agent process: ours, without the plugin's Python setup or
    KiCad's API session, which the agent has no use for."""
    env = dict(os.environ)
    for name in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "KICAD_API_SOCKET",
                 "KICAD_API_TOKEN"):  # fmt: skip
        env.pop(name, None)
    venv_bin = os.path.normcase(str(Path(sys.prefix) / ("Scripts" if sys.platform == "win32"
                                                         else "bin")))  # fmt: skip
    if sys.prefix != sys.base_prefix:  # running in a virtual environment: drop it from PATH
        parts = env.get("PATH", "").split(os.pathsep)
        env["PATH"] = os.pathsep.join(p for p in parts if os.path.normcase(p) != venv_bin)
    env.update(extra or {})
    return env


def spawn(command: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
    """Start an agent with pipes for its protocol and no console window."""
    return subprocess.Popen(command, cwd=str(cwd), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", bufsize=1,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # fmt: skip


def drain(stream, name: str, keep: list[str], limit: int = 40) -> None:
    """Log an agent's stderr and keep its last lines for an error message."""
    for line in stream:
        line = line.rstrip()
        if line:
            log.info("%s: %s", name, line)
            keep.append(line)
            del keep[:-limit]
