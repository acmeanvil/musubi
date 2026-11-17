"""musubi's own agent, run in this process: the Claude API or any local model server.

Its model menu lists the Claude models (when the anthropic package is installed) and
whatever the local OpenAI-compatible servers in settings offer (Ollama and LM Studio by
default), so one agent covers hosted and local models. Switching between providers
starts the conversation over, because they keep it in different formats.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from importlib.util import find_spec
from urllib.parse import urlparse

from musubi.window import events as ev
from musubi.window.base import Connector
from musubi.window.catalog import secret

CLAUDE_MODELS = [("claude-opus-5-5", "Opus 5.5", "best for complex design work"),
                 ("claude-fable-5-2", "Fable 5.2", "for the hardest problems"),
                 ("claude-sonnet-5-5", "Sonnet 5.5", "fast and capable"),
                 ("claude-haiku-5-5", "Haiku 5.5", "fastest")]  # fmt: skip
KEY = "ANTHROPIC_API_KEY"


def local_models(url: str, timeout: float = 0.8) -> list[str]:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/models", timeout=timeout) as r:
            data = json.loads(r.read())
    except (OSError, ValueError):
        return []
    return [str(m["id"]) for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]


def server_name(url: str) -> str:
    port = urlparse(url).port
    return {11434: "Ollama", 1234: "LM Studio"}.get(port, urlparse(url).netloc or url)


class Builtin(Connector):
    def start(self) -> None:
        self.set_status("connecting")
        choices = []
        if find_spec("anthropic"):
            note = "" if secret(KEY) else "needs a Claude API key (Settings)"
            choices += [ev.choice(f"claude:{m}", name, note or desc, "Claude API")
                        for m, name, desc in CLAUDE_MODELS]  # fmt: skip
        for url in self.settings.local_servers:
            group = server_name(url)
            choices += [ev.choice(f"local:{url}|{m}", m, "on this computer", group)
                        for m in local_models(url)]  # fmt: skip
        if not choices:
            raise RuntimeError("no model is available: start a local model server (Ollama "
                               "or LM Studio), or install the anthropic package for Claude")  # fmt: skip
        values = [c["value"] for c in choices]
        wanted = self.settings.pref(self.spec.id, "model")
        if wanted not in values:
            local = [v for v in values if v.startswith("local:")]
            wanted = values[0] if secret(KEY) or not local else local[0]
        self._choices = choices
        self._stop = False
        self._use(wanted)
        self.set_status("ready")

    def _use(self, value: str) -> None:
        from musubi.agent.agent import Agent
        from musubi.agent.providers import AnthropicProvider, OpenAIProvider

        kind, _, rest = value.partition(":")
        if kind == "claude":
            provider = AnthropicProvider(rest, api_key=secret(KEY))
        else:
            url, _, model = rest.rpartition("|")
            provider = OpenAIProvider(model, base_url=url)
        self.agent_ = Agent(self.root, provider)
        self.current = value
        self.emit(ev.options([ev.option("model", "Model", "model", value, self._choices)]))
        where = "leaves this computer" if provider.remote else "stays on this computer"
        self.emit(ev.notice(f"Musubi agent on {provider.model}; the design {where}."))

    def prompt(self, text: str) -> None:
        self._stop = False
        self.set_status("busy")
        threading.Thread(target=self._turn, args=(text,), daemon=True).start()

    def _turn(self, text: str) -> None:
        from musubi.agent.providers import ProviderError

        state = {"tool": ""}

        def on_event(e) -> None:
            if e.kind == "text":
                self.emit(ev.text(e.text))
            elif e.kind == "tool_call":
                state["tool"] = self.new_ask_id().replace("ask", "tool")
                detail = ev.brief(e.data.get("arguments", {}))
                title = f"{e.text} · {detail}" if detail else e.text
                self.emit(ev.tool(state["tool"], title=title, kind=ev.musubi_kind(e.text),
                                  status="running"))  # fmt: skip
            elif e.kind in ("tool_result", "error") and e.data.get("name") and state["tool"]:
                self.emit(ev.tool(state["tool"], status="done" if e.kind == "tool_result"
                                  else "failed", output=[ev.out_text(e.text)]))  # fmt: skip
            elif e.kind == "error":
                self.emit(ev.notice(e.text, "warning"))
            elif e.kind == "usage":
                t = e.data
                self.emit(ev.usage(t.get("input", 0) + t.get("output", 0), 0, {
                    "model": self.agent_.provider.model, "input": t.get("input", 0),
                    "output": t.get("output", 0), "cache_read": 0, "cache_write": 0,
                    "requests": t.get("requests", 0)}))

        reason = "end_turn"
        try:
            self.agent_.ask(text, on_event, should_stop=lambda: self._stop or self.closed)
            if self._stop:
                reason = "cancelled"
        except ProviderError as exc:
            self.emit(ev.notice(str(exc), "danger"))
            reason = "error"
        except Exception as exc:  # noqa: BLE001 - report it; the window stays usable
            self.emit(ev.notice(f"{type(exc).__name__}: {exc}", "danger"))
            reason = "error"
        self.emit(ev.turn_end(reason))
        self.set_status("ready")

    def cancel(self) -> None:
        super().cancel()
        self._stop = True
        self.emit(ev.notice("Stopping after the current step…"))

    def set_option(self, option_id: str, value: str) -> None:
        if option_id != "model" or value == self.current:
            return
        try:
            self._use(value)
        except Exception as exc:  # noqa: BLE001 - e.g. the provider's package is missing
            self.emit(ev.notice(f"Could not switch: {exc}", "warning"))
            return
        self.settings.set_pref(self.spec.id, "model", value)
        self.emit(ev.notice("The conversation starts over with the new model."))
