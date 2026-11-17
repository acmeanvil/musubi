"""The conversation behind the window: the running connector and everything it said.

The event log is kept for the life of the server, so a window that closes and opens
again (or a second window) replays it and carries on. Switching agents keeps the log:
the new agent starts a new conversation below the old one's transcript.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from musubi.window import events as ev
from musubi.window.approvals import Approvals
from musubi.window.base import Connector, log
from musubi.window.catalog import AgentSpec, Settings, agents, default_agent, find


def connector_class(spec: AgentSpec) -> type[Connector]:
    if spec.kind == "claude-code":
        from musubi.window.claude_code import ClaudeCode

        return ClaudeCode
    if spec.kind == "builtin":
        from musubi.window.builtin import Builtin

        return Builtin
    from musubi.window.acp import AcpAgent

    return AcpAgent


class Hub:
    def __init__(self, root: Path, mcp_url: str, settings: Settings | None = None) -> None:
        self.root = Path(root)
        self.mcp_url = mcp_url
        self.settings = settings or Settings()
        self.events: list[dict] = []
        self.connector: Connector | None = None
        self.state = "idle"
        self._lock = threading.Lock()
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self.approvals = Approvals(self.settings, self._approvals_changed)
        self.emit(self.approvals.event())

    def _approvals_changed(self) -> None:
        self.emit(self.approvals.event())
        if self.connector:  # a prompt that is open now may be allowed
            self.connector.reconsider()

    # --- the event log ------------------------------------------------------------------
    def emit(self, event: dict, source: Connector | None = None) -> None:
        if source is not None and source is not self.connector:
            return  # a connector that was replaced is still winding down
        if event["type"] == "status":
            self.state = event["state"]
        elif event["type"] == "turn_end" and self.state == "busy":
            self.state = "ready"
        with self._lock:
            event["seq"] = len(self.events)
            self.events.append(event)
            waiters = list(self._waiters)
        for loop, flag in waiters:
            loop.call_soon_threadsafe(flag.set)

    def since(self, seq: int, flag: tuple | None = None) -> list[dict]:
        """The events from `seq` on. With `flag`, it is registered first, so an event
        emitted right after this call is not missed."""
        with self._lock:
            if flag:
                flag[1].clear()
                self._waiters.add(flag)
            return self.events[seq:]

    def forget(self, flag: tuple) -> None:
        with self._lock:
            self._waiters.discard(flag)

    # --- actions ------------------------------------------------------------------------
    def ensure_started(self) -> None:
        if self.connector is None:
            self.switch(default_agent(self.settings).id, remember=False)

    def switch(self, agent_id: str, remember: bool = True) -> None:
        spec = find(self.settings, agent_id)
        if spec is None or not spec.available:
            why = spec.missing if spec else "unknown agent"
            self.emit(ev.notice(f"Can't start {spec.name if spec else agent_id}: {why}",
                                "warning"))  # fmt: skip
            return
        old, self.connector = self.connector, None
        if old is not None:
            threading.Thread(target=old.close, daemon=True).start()
            self.emit(ev.notice(f"Switched to {spec.name}. It starts a new conversation; the "
                                "transcript above is for reference."))  # fmt: skip
            self.approvals.new_conversation()
        if remember:
            self.settings.default_agent = spec.id
        connector = connector_class(spec)(spec, self.root, self.mcp_url, self.settings,
                                          lambda e: self.emit(e, connector))  # fmt: skip
        connector.approvals = self.approvals
        self.connector = connector
        threading.Thread(target=self._start, args=(connector,), daemon=True,
                         name=f"start-{spec.id}").start()  # fmt: skip

    def _start(self, connector: Connector) -> None:
        try:
            connector.start()
        except Exception as exc:  # noqa: BLE001 - shown in the window; another agent can be chosen
            log.exception("starting %s", connector.spec.id)
            if connector is self.connector:
                connector.close()
                self.emit(ev.notice(f"{connector.spec.name} did not start: {exc}", "danger"))
                self.emit(ev.status("disconnected", connector.agent, str(exc)))

    def new_conversation(self) -> None:
        agent_id = self.connector.spec.id if self.connector else default_agent(self.settings).id
        old, self.connector = self.connector, None
        if old is not None:
            threading.Thread(target=old.close, daemon=True).start()
        self.emit({"type": "clear"})
        self.approvals.new_conversation()
        self.switch(agent_id, remember=False)

    def set_approvals(self, mode: str | None = None, clear: bool = False) -> None:
        if clear:
            self.approvals.clear()
        if mode:
            self.approvals.set_mode(mode)

    def prompt(self, text: str) -> str | None:
        """Send a prompt; returns why it wasn't sent, if it wasn't."""
        c = self.connector
        if c is None or self.state != "ready":
            return "the agent is not ready" if self.state != "busy" else "the agent is busy"
        self.emit(ev.user(text))
        try:
            c.prompt(text)
        except (OSError, RuntimeError) as exc:
            self.emit(ev.notice(f"Could not send it: {exc}", "danger"))
        return None

    def cancel(self) -> None:
        if self.connector:
            self.connector.cancel()

    def answer(self, ask_id: str, option_id: str | None) -> None:
        if self.connector:
            self.connector.answer(ask_id, option_id)

    def set_option(self, option_id: str, value: str) -> None:
        if self.connector:
            threading.Thread(target=self.connector.set_option, args=(option_id, value),
                             daemon=True).start()  # fmt: skip

    def info(self) -> dict:
        c = self.connector
        return {"project": str(self.root.resolve()), "name": self.root.name,
                "agent": c.agent if c else None,
                "agents": [a.to_dict() for a in agents(self.settings)],
                "local_servers": self.settings.local_servers}  # fmt: skip

    def close(self) -> None:
        if self.connector:
            self.connector.close()
            self.connector = None
