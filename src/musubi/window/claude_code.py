"""Claude Code, through its CLI's stream-json protocol (the one the Agent SDKs use).

    claude -p --input-format stream-json --output-format stream-json --verbose
           --include-partial-messages --permission-prompt-tool stdio
           --mcp-config {"mcpServers": {"musubi": {"type": "http", "url": ...}}}

Prompts go in as {"type": "user", ...} lines. Out come streaming deltas, whole assistant
and user (tool result) messages, and a "result" line at the end of each turn. Both sides
send control requests ({"type": "control_request", "request_id", "request": {"subtype"}}):
we send initialize, interrupt, set_model and set_permission_mode; the CLI sends
can_use_tool when it needs permission, and withdraws it with control_cancel_request.
"""

from __future__ import annotations

import itertools
import json
import threading
from typing import Any

from musubi.window import events as ev
from musubi.window.base import (
    ALLOW_ALWAYS,
    ALLOW_ONCE,
    REJECT,
    Connector,
    child_environment,
    drain,
    log,
    spawn,
)

MODES = [
    ev.choice("default", "Ask first", "asks before edits and commands"),
    ev.choice("acceptEdits", "Accept edits", "edits files without asking; asks for commands"),
    ev.choice("plan", "Plan", "reads and plans, changes nothing"),
]
KINDS = {"Read": "read", "Write": "edit", "Edit": "edit", "MultiEdit": "edit",
         "NotebookEdit": "edit", "Bash": "execute", "PowerShell": "execute", "Glob": "search",
         "Grep": "search", "WebFetch": "fetch", "WebSearch": "fetch", "Task": "think",
         "Agent": "think"}  # fmt: skip
TERMINAL_TOOLS = ("Bash", "PowerShell")


class ClaudeCode(Connector):
    def start(self) -> None:
        self.set_status("connecting")
        mcp = {"mcpServers": {"musubi": {"type": "http", "url": self.mcp_url}}}
        command = [*self.spec.command, "--output-format", "stream-json", "--verbose",
                   "--input-format", "stream-json", "--include-partial-messages",
                   "--permission-prompt-tool", "stdio", "--mcp-config", json.dumps(mcp),
                   "--allowedTools", "mcp__musubi",  # the design's autonomy level governs these
                   "--append-system-prompt", self.system_prompt()]  # fmt: skip
        model = self.settings.pref(self.spec.id, "model")
        if model and model != "default":
            command += ["--model", model]
        mode = self.settings.pref(self.spec.id, "mode") or "default"
        command += ["--permission-mode", mode]
        self._write_lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, list]] = {}
        self._cli_asks: dict[str, str] = {}  # the CLI's request id -> our prompt id
        self._seq = itertools.count(1)
        self._tools: dict[str, dict] = {}  # tool_use_id -> {name, input}
        self._stderr: list[str] = []
        self._cancelled = False
        self._context = 0
        self._totals = {"model": "", "input": 0, "output": 0, "cache_read": 0,
                        "cache_write": 0, "requests": 0, "cost": None}  # fmt: skip
        self.proc = spawn(command, self.root, child_environment(self.spec.env))
        threading.Thread(target=self._read, daemon=True, name="claude-out").start()
        threading.Thread(target=drain, args=(self.proc.stderr, "claude", self._stderr),
                         daemon=True, name="claude-err").start()  # fmt: skip
        init = self._request({"subtype": "initialize", "hooks": None}, timeout=120)
        models = [ev.choice(m.get("value", ""), m.get("displayName") or m.get("value", ""),
                            m.get("description", "")) for m in init.get("models", [])
                  if m.get("value")]  # fmt: skip
        self._options = []
        if models:
            current = model if model in {m["value"] for m in models} else models[0]["value"]
            self._options.append(ev.option("model", "Model", "model", current, models))
        mode = init.get("current_permission_mode") or mode
        modes = list(MODES)
        if mode not in {m["value"] for m in modes}:
            modes.append(ev.choice(mode, mode))
        self._options.append(ev.option("mode", "Mode", "mode", mode, modes))
        self.emit(ev.options(self._options))
        self.set_status("ready")

    # --- actions ------------------------------------------------------------------------
    def prompt(self, text: str) -> None:
        self._cancelled = False
        self.set_status("busy")
        self._send({"type": "user", "message": {"role": "user", "content": text},
                    "parent_tool_use_id": None, "session_id": ""})  # fmt: skip

    def cancel(self) -> None:
        self._cancelled = True
        super().cancel()
        threading.Thread(target=self._request_quietly, args=({"subtype": "interrupt"},),
                         daemon=True).start()  # fmt: skip

    def set_option(self, option_id: str, value: str) -> None:
        request = ({"subtype": "set_model", "model": None if value == "default" else value}
                   if option_id == "model" else
                   {"subtype": "set_permission_mode", "mode": value})  # fmt: skip
        try:
            self._request(request)
        except RuntimeError as exc:
            self.emit(ev.notice(f"Claude Code did not change the {option_id}: {exc}", "warning"))
            return
        for opt in self._options:
            if opt["id"] == option_id:
                opt["current"] = value
        self.settings.set_pref(self.spec.id, option_id, value)
        self.emit(ev.options(self._options))

    def close(self) -> None:
        super().close()
        proc = getattr(self, "proc", None)
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()  # the CLI ends at the end of its input
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001 - it didn't stop by itself
                proc.kill()

    # --- the protocol -------------------------------------------------------------------
    def _send(self, message: dict) -> None:
        with self._write_lock:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

    def _request(self, request: dict, timeout: float = 30) -> dict:
        request_id = f"req_{next(self._seq)}"
        done, holder = threading.Event(), []
        self._pending[request_id] = (done, holder)
        self._send({"type": "control_request", "request_id": request_id, "request": request})
        if not done.wait(timeout):
            self._pending.pop(request_id, None)
            raise RuntimeError(f"no answer to {request['subtype']}")
        result = holder[0]
        if isinstance(result, Exception):
            raise result
        return result

    def _request_quietly(self, request: dict) -> None:
        try:
            self._request(request)
        except (RuntimeError, OSError) as exc:
            log.info("claude %s: %s", request["subtype"], exc)

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                log.info("claude: %s", line.rstrip())
                continue
            try:
                self._dispatch(message)
            except Exception:  # noqa: BLE001 - one odd message must not end the session
                log.exception("claude: could not handle %s", line[:300])
        for done, holder in self._pending.values():
            holder.append(RuntimeError("Claude Code stopped"))
            done.set()
        if not self.closed:
            detail = self._stderr[-1] if self._stderr else f"exit code {self.proc.poll()}"
            self.emit(ev.notice(f"Claude Code stopped: {detail}", "danger"))
            self.set_status("disconnected", detail)

    def _dispatch(self, m: dict) -> None:
        kind = m.get("type")
        if kind == "control_response":
            response = m.get("response", {})
            pending = self._pending.pop(response.get("request_id", ""), None)
            if pending:
                pending[1].append(RuntimeError(response.get("error", "failed"))
                                  if response.get("subtype") == "error"
                                  else response.get("response") or {})  # fmt: skip
                pending[0].set()
        elif kind == "control_request":
            threading.Thread(target=self._answer_cli, args=(m,), daemon=True).start()
        elif kind == "control_cancel_request":
            ask_id = self._cli_asks.pop(m.get("request_id", ""), None)
            if ask_id:
                self.withdraw(ask_id)
        elif m.get("parent_tool_use_id"):
            return  # a subagent's own steps: its tool card covers them
        elif kind == "stream_event":
            self._stream(m.get("event", {}))
        elif kind == "assistant":
            self._assistant(m)
        elif kind == "user":
            self._results(m)
        elif kind == "result":
            self._turn_ended(m)
        elif kind == "system" and m.get("subtype") == "init":
            self._totals["model"] = m.get("model", "")
        elif kind == "system" and m.get("subtype") == "compact_boundary":
            self.emit(ev.notice("The conversation was compacted to fit the context."))
        elif kind == "rate_limit_event":
            info = m.get("rate_limit_info", {})
            if info.get("status") not in (None, "allowed", "allowed_warning"):
                self.emit(ev.notice(f"Claude usage limit reached ({info.get('status')}).",
                                    "warning"))  # fmt: skip

    def _stream(self, e: dict) -> None:
        if e.get("type") == "content_block_delta":
            delta = e.get("delta", {})
            if delta.get("type") == "text_delta" and delta.get("text"):
                self.emit(ev.text(delta["text"]))
            elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                self.emit(ev.thought(delta["thinking"]))
        elif e.get("type") in ("message_start", "message_delta"):
            u = (e.get("message") or {}).get("usage") or e.get("usage") or {}
            used = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                     "cache_creation_input_tokens",
                                                     "output_tokens"))  # fmt: skip
            if used:
                self._used = used
                self.emit(ev.usage(used, self._context, self._usage_totals()))

    def _assistant(self, m: dict) -> None:
        message = m.get("message", {})
        if m.get("error"):  # e.g. authentication_failed: the text says what to do
            said = " ".join(b.get("text", "") for b in message.get("content", [])
                            if b.get("type") == "text")  # fmt: skip
            self.emit(ev.notice(said or f"Claude Code: {m['error']}", "danger"))
            return
        for block in message.get("content", []):
            if block.get("type") != "tool_use":
                continue
            name, args = block.get("name", ""), block.get("input") or {}
            self._tools[block["id"]] = {"name": name, "input": args}
            if name == "TodoWrite":
                self.emit(ev.plan([{"content": t.get("content", ""),
                                    "status": {"in_progress": "active", "completed": "done"}
                                    .get(t.get("status"), "pending")}
                                   for t in args.get("todos", [])]))  # fmt: skip
                continue
            self.emit(ev.tool(block["id"], title=_title(name, args), kind=_kind(name),
                              status="running", output=_edit_output(name, args)))  # fmt: skip

    def _results(self, m: dict) -> None:
        content = m.get("message", {}).get("content")
        if not isinstance(content, list):
            return
        for block in content:
            if block.get("type") != "tool_result":
                continue
            call = self._tools.get(block.get("tool_use_id", ""), {})
            name = call.get("name", "")
            if name == "TodoWrite":
                continue
            failed = bool(block.get("is_error"))
            body = _result_text(block.get("content"))
            output = _edit_output(name, call.get("input") or {})
            if output and not failed:
                pass  # the diff says it; "The file was updated" adds nothing
            elif name in TERMINAL_TOOLS:
                output = [*(output or []), ev.out_terminal(body)]
            elif body:
                output = [*(output or []), ev.out_text(body)]
            self.emit(ev.tool(block.get("tool_use_id", ""), status="failed" if failed else "done",
                              output=output))  # fmt: skip

    def _turn_ended(self, m: dict) -> None:
        u = m.get("usage") or {}
        t = self._totals
        t["input"] += int(u.get("input_tokens") or 0)
        t["output"] += int(u.get("output_tokens") or 0)
        t["cache_read"] += int(u.get("cache_read_input_tokens") or 0)
        t["cache_write"] += int(u.get("cache_creation_input_tokens") or 0)
        t["requests"] += int(m.get("num_turns") or 0)
        if m.get("total_cost_usd") is not None:  # the session's so far, unlike the tokens
            t["cost"] = [float(m["total_cost_usd"]), "USD"]
        for model_usage in (m.get("modelUsage") or {}).values():
            self._context = max(self._context, int(model_usage.get("contextWindow") or 0))
        if getattr(self, "_used", 0):  # now with the context size and the turn's totals
            self.emit(ev.usage(self._used, self._context, self._usage_totals()))
        if m.get("is_error") and not self._cancelled:
            said = "; ".join(m.get("errors") or []) or m.get("result") or m.get("subtype", "")
            self.emit(ev.notice(f"Claude Code: {said}", "danger"))
        reason = "cancelled" if self._cancelled else {
            "max_tokens": "max_tokens", "refusal": "refusal"}.get(m.get("stop_reason"),
                                                                  "end_turn")  # fmt: skip
        self.emit(ev.turn_end(reason))
        self.set_status("ready")

    def _usage_totals(self) -> dict:
        t = dict(self._totals)
        if not t["cost"]:
            t.pop("cost")
        return t

    def _answer_cli(self, m: dict) -> None:
        request = m.get("request", {})
        response: dict[str, Any]
        if request.get("subtype") == "can_use_tool":
            name, args = request.get("tool_name", ""), request.get("input") or {}
            suggestions = request.get("permission_suggestions") or []
            title = request.get("title") or (f"{request.get('display_name') or name}: "
                                             f"{ev.brief(args, 160)}")  # fmt: skip
            options = [ALLOW_ONCE, *([ALLOW_ALWAYS] if suggestions else []), REJECT]
            ask_id = self.new_ask_id()
            self._cli_asks[m["request_id"]] = ask_id
            choice = self.ask(title, options, ask_id)
            self._cli_asks.pop(m["request_id"], None)
            if choice in ("allow_once", "allow_always"):
                response = {"behavior": "allow", "updatedInput": args}
                if choice == "allow_always":
                    response["updatedPermissions"] = suggestions
            else:
                response = {"behavior": "deny", "message": "The user declined this."}
                if choice is None:
                    response["interrupt"] = True
            reply = {"subtype": "success", "request_id": m["request_id"], "response": response}
        else:
            reply = {"subtype": "error", "request_id": m["request_id"],
                     "error": f"musubi does not handle {request.get('subtype')}"}  # fmt: skip
        try:
            self._send({"type": "control_response", "response": reply})
        except OSError:
            pass  # the CLI is gone


def _kind(name: str) -> str:
    if name.startswith("mcp__musubi__"):
        return ev.musubi_kind(name)
    return KINDS.get(name, "other")


def _title(name: str, args: dict) -> str:
    if name.startswith("mcp__"):
        server, _, tool = name[5:].partition("__")
        label = tool if server == "musubi" else f"{server}: {tool}"
        detail = ev.brief(args)
        return f"{label} · {detail}" if detail else label
    detail = ev.brief(args)
    return f"{name} · {detail}" if detail else name


def _edit_output(name: str, args: dict) -> list[dict] | None:
    path = str(args.get("file_path") or args.get("notebook_path") or "")
    if name == "Edit":
        return [ev.out_diff(path, args.get("old_string", ""), args.get("new_string", ""))]
    if name == "MultiEdit":
        return [ev.out_diff(path, e.get("old_string", ""), e.get("new_string", ""))
                for e in args.get("edits", [])]  # fmt: skip
    if name == "Write":
        return [ev.out_diff(path, None, args.get("content", ""))]
    return None


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")  # fmt: skip
    return ""
