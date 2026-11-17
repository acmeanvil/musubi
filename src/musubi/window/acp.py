"""Any Agent Client Protocol agent (agentclientprotocol.com), over its stdin and stdout.

JSON-RPC 2.0, one message per line. We call initialize, session/new (handing the agent
musubi's MCP server), session/prompt, session/set_config_option, session/set_mode and
session/set_model, and send session/cancel. The agent sends session/update notifications
and asks session/request_permission. We offer no file system or terminal of our own
(those capabilities are false), so the agent uses its own tools.
"""

from __future__ import annotations

import itertools
import json
import sys
import threading
from typing import Any

from musubi import __version__
from musubi.window import events as ev
from musubi.window.base import Connector, child_environment, drain, log, spawn

STATUS = {"pending": "pending", "in_progress": "running", "completed": "done",
          "failed": "failed"}  # fmt: skip
PLAN = {"pending": "pending", "in_progress": "active", "completed": "done"}
STOP = {"end_turn": "end_turn", "max_tokens": "max_tokens", "max_turn_requests": "max_turns",
        "refusal": "refusal", "cancelled": "cancelled"}  # fmt: skip
KINDS = {"read", "edit", "delete", "move", "search", "execute", "think", "fetch"}


class AcpError(RuntimeError):
    def __init__(self, error: dict) -> None:
        super().__init__(error.get("message", "error"))
        self.code = error.get("code")
        self.data = error.get("data")


class AcpAgent(Connector):
    def start(self) -> None:
        self.set_status("connecting")
        self._write_lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, list]] = {}
        self._seq = itertools.count(1)
        self._stderr: list[str] = []
        self._options: list[dict] = []
        self._modes: dict | None = None
        self._models: dict | None = None
        self._kinds: dict[str, str] = {}  # tool call id -> kind, for approvals
        self.proc = spawn(self.spec.command, self.root, child_environment(self.spec.env))
        threading.Thread(target=self._read, daemon=True, name=f"{self.spec.id}-out").start()
        threading.Thread(target=drain, args=(self.proc.stderr, self.spec.id, self._stderr),
                         daemon=True, name=f"{self.spec.id}-err").start()  # fmt: skip
        init = self._call("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "musubi", "title": "Musubi", "version": __version__},
        }, timeout=300)  # npx may download the agent first  # fmt: skip
        caps = init.get("agentCapabilities") or {}
        if (caps.get("mcpCapabilities") or {}).get("http"):
            servers = [{"type": "http", "name": "musubi", "url": self.mcp_url, "headers": []}]
        else:  # stdio is the one every agent supports: run musubi's MCP server for it
            servers = [{"name": "musubi", "command": sys.executable,
                        "args": ["-m", "musubi", "mcp", str(self.root), "--client",
                                 self.spec.id],
                        "env": [{"name": "PYTHONPATH", "value": _musubi_path()}]}]  # fmt: skip
        try:
            session = self._call("session/new", {"cwd": str(self.root), "mcpServers": servers},
                                 timeout=120)  # fmt: skip
        except AcpError as exc:
            methods = [m.get("name", m.get("id", "")) for m in init.get("authMethods") or []]
            if methods:
                raise RuntimeError(f"{self.spec.name} needs you to sign in first "
                                   f"({', '.join(methods)}); run it once in a terminal, "
                                   "then start it again here.") from exc  # fmt: skip
            raise
        self.session_id = session["sessionId"]
        self._apply_session(session)
        self._restore_preferences()
        self.set_status("ready")

    def _apply_session(self, s: dict) -> None:
        if s.get("modes"):
            self._modes = s["modes"]
        if s.get("models"):
            self._models = s["models"]
        if s.get("configOptions") is not None:
            self._config = s["configOptions"]
        self._publish_options()

    def _publish_options(self) -> None:
        opts = _config_options(getattr(self, "_config", None) or [])
        cats = {o["category"] for o in opts}
        if self._models and "model" not in cats:
            m = self._models
            opts.append(ev.option("_model", "Model", "model", m.get("currentModelId", ""),
                                  [ev.choice(x["modelId"], x.get("name") or x["modelId"],
                                             x.get("description") or "")
                                   for x in m.get("availableModels", [])]))  # fmt: skip
        if self._modes and "mode" not in cats:
            m = self._modes
            opts.append(ev.option("_mode", "Mode", "mode", m.get("currentModeId", ""),
                                  [ev.choice(x["id"], x.get("name") or x["id"],
                                             x.get("description") or "")
                                   for x in m.get("availableModes", [])]))  # fmt: skip
        self._options = opts
        self.emit(ev.options(opts))

    def _restore_preferences(self) -> None:
        for opt in self._options:
            wanted = self.settings.pref(self.spec.id, opt["category"])
            if wanted and wanted != opt["current"] and any(c["value"] == wanted
                                                           for c in opt["choices"]):  # fmt: skip
                self._set(opt["id"], wanted, remember=False)

    # --- actions ------------------------------------------------------------------------
    def prompt(self, text: str) -> None:
        self.set_status("busy")
        threading.Thread(target=self._turn, args=(text,), daemon=True).start()

    def _turn(self, text: str) -> None:
        try:
            result = self._call("session/prompt", {"sessionId": self.session_id,
                                                   "prompt": [{"type": "text", "text": text}]},
                                timeout=None)  # fmt: skip
            reason = STOP.get(result.get("stopReason", ""), "end_turn")
        except (AcpError, RuntimeError, OSError) as exc:
            self.emit(ev.notice(f"{self.spec.name}: {exc}", "danger"))
            reason = "error"
        self.emit(ev.turn_end(reason))
        if not self.closed and self.proc.poll() is None:
            self.set_status("ready")

    def cancel(self) -> None:
        super().cancel()
        self._notify("session/cancel", {"sessionId": self.session_id})

    def set_option(self, option_id: str, value: str) -> None:
        self._set(option_id, value, remember=True)

    def _set(self, option_id: str, value: str, remember: bool) -> None:
        opt = next((o for o in self._options if o["id"] == option_id), None)
        try:
            if option_id == "_mode":
                self._call("session/set_mode", {"sessionId": self.session_id, "modeId": value})
                self._modes["currentModeId"] = value
            elif option_id == "_model":
                self._call("session/set_model", {"sessionId": self.session_id,
                                                 "modelId": value})  # fmt: skip
                self._models["currentModelId"] = value
            else:
                result = self._call("session/set_config_option", {
                    "sessionId": self.session_id, "configId": option_id, "value": value})
                self._config = result.get("configOptions", self._config)
        except (AcpError, RuntimeError) as exc:
            self.emit(ev.notice(f"{self.spec.name} did not change it: {exc}", "warning"))
            return
        if remember and opt:
            self.settings.set_pref(self.spec.id, opt["category"], value)
        self._publish_options()

    def close(self) -> None:
        super().close()
        proc = getattr(self, "proc", None)
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001 - it didn't stop by itself
                proc.kill()

    # --- JSON-RPC -----------------------------------------------------------------------
    def _send(self, message: dict) -> None:
        with self._write_lock:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.proc.stdin.flush()

    def _notify(self, method: str, params: dict) -> None:
        try:
            self._send({"method": method, "params": params})
        except OSError:
            pass

    def _call(self, method: str, params: dict, timeout: float | None = 60) -> dict:
        call_id = next(self._seq)
        done, holder = threading.Event(), []
        self._pending[call_id] = (done, holder)
        self._send({"id": call_id, "method": method, "params": params})
        if not done.wait(timeout):
            self._pending.pop(call_id, None)
            raise RuntimeError(f"{self.spec.name} did not answer {method}")
        result = holder[0]
        if isinstance(result, Exception):
            raise result
        return result or {}

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                log.info("%s: %s", self.spec.id, line.rstrip())
                continue
            try:
                self._dispatch(message)
            except Exception:  # noqa: BLE001 - one odd message must not end the session
                log.exception("%s: could not handle %s", self.spec.id, line[:300])
        for done, holder in list(self._pending.values()):
            holder.append(RuntimeError(f"{self.spec.name} stopped"))
            done.set()
        if not self.closed:
            detail = self._stderr[-1] if self._stderr else f"exit code {self.proc.poll()}"
            self.emit(ev.notice(f"{self.spec.name} stopped: {detail}", "danger"))
            self.set_status("disconnected", detail)

    def _dispatch(self, m: dict) -> None:
        if "method" not in m:  # a response to one of our calls
            pending = self._pending.pop(m.get("id"), None)
            if pending:
                pending[1].append(AcpError(m["error"]) if "error" in m else m.get("result"))
                pending[0].set()
        elif "id" in m:  # a request from the agent
            threading.Thread(target=self._serve, args=(m,), daemon=True).start()
        elif m["method"] == "session/update":
            self._update((m.get("params") or {}).get("update") or {})

    def _serve(self, m: dict) -> None:
        params = m.get("params") or {}
        if m["method"] == "session/request_permission":
            call = params.get("toolCall") or {}
            title = call.get("title") or "The agent asks for permission"
            options = [{"id": o["optionId"], "label": o.get("name") or o["optionId"],
                        "kind": o.get("kind", "reject_once")}
                       for o in params.get("options", [])]  # fmt: skip
            call_id = call.get("toolCallId")
            if call_id:
                self._tool_update(call)
            key = self._kinds.get(call_id) or call.get("kind") or None
            choice = self.ask(title, options, key=key if key != "other" else title,
                              tool_id=call_id)  # fmt: skip
            outcome = ({"outcome": "selected", "optionId": choice} if choice
                       else {"outcome": "cancelled"})  # fmt: skip
            reply: dict[str, Any] = {"id": m["id"], "result": {"outcome": outcome}}
        else:
            reply = {"id": m["id"], "error": {"code": -32601,
                                              "message": f"musubi does not offer {m['method']}"}}
        try:
            self._send(reply)
        except OSError:
            pass

    def _update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        content = u.get("content") or {}
        if kind == "agent_message_chunk" and content.get("type") == "text":
            self.emit(ev.text(content.get("text", "")))
        elif kind == "agent_thought_chunk" and content.get("type") == "text":
            self.emit(ev.thought(content.get("text", "")))
        elif kind == "user_message_chunk" and content.get("type") == "text":
            self.emit(ev.user(content.get("text", "")))
        elif kind in ("tool_call", "tool_call_update"):
            self._tool_update(u)
        elif kind == "plan":
            self.emit(ev.plan([{"content": e.get("content", ""),
                                "status": PLAN.get(e.get("status"), "pending")}
                               for e in u.get("entries", [])]))  # fmt: skip
        elif kind == "current_mode_update" and self._modes:
            self._modes["currentModeId"] = u.get("currentModeId", "")
            self._publish_options()
        elif kind in ("config_option_update", "config_options_update"):
            self._config = u.get("configOptions", [])
            self._publish_options()
        elif kind == "usage_update":
            cost = u.get("cost") or {}
            totals = {"cost": [cost["amount"], cost.get("currency", "USD")]} if cost else None
            self.emit(ev.usage(int(u.get("used") or 0), int(u.get("size") or 0), totals))

    def _tool_update(self, u: dict) -> None:
        output = None
        if u.get("content") is not None:
            output = []
            for c in u["content"]:
                if c.get("type") == "diff":
                    output.append(ev.out_diff(c.get("path", ""), c.get("oldText"),
                                              c.get("newText", "")))  # fmt: skip
                elif c.get("type") == "content" and (c.get("content") or {}).get("type") == "text":
                    output.append(ev.out_text(c["content"].get("text", "")))
                elif c.get("type") == "terminal":
                    output.append(ev.out_terminal("(output in the agent's terminal)"))
        kind = u.get("kind")
        if kind and u.get("toolCallId"):
            self._kinds[u["toolCallId"]] = kind if kind in KINDS else "other"
        self.emit(ev.tool(u.get("toolCallId", ""), title=u.get("title"),
                          kind=(kind if kind in KINDS else "other") if kind else None,
                          status=STATUS.get(u.get("status", "")), output=output))  # fmt: skip


def _config_options(options: list[dict]) -> list[dict]:
    """Select-style ACP session config options, in our shape."""
    found = []
    for o in options:
        if o.get("type", "select") != "select":
            continue
        choices = []
        for item in o.get("options", []):
            if "options" in item:  # a group
                choices += [ev.choice(c["value"], c.get("name") or c["value"],
                                      c.get("description") or "", item.get("name", ""))
                            for c in item["options"]]  # fmt: skip
            else:
                choices.append(ev.choice(item["value"], item.get("name") or item["value"],
                                         item.get("description") or ""))  # fmt: skip
        category = o.get("category") if o.get("category") in ("model", "mode") else "other"
        found.append(ev.option(o["id"], o.get("name", o["id"]), category,
                               str(o.get("currentValue", "")), choices))  # fmt: skip
    return found


def _musubi_path() -> str:
    from pathlib import Path

    import musubi

    return str(Path(musubi.__file__).resolve().parent.parent)
