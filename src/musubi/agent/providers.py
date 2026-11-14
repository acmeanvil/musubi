"""Model providers for the built-in agent.

A provider keeps the conversation in its own API's format (so nothing a model returns,
such as Claude's thinking blocks, is lost between turns) and exposes three steps:
add a user message, ask for the next reply, add tool results.

- AnthropicProvider: Claude through the Messages API (`pip install musubi[agent]`).
- OpenAIProvider: any OpenAI-compatible chat endpoint (Ollama, llama.cpp, LM Studio,
  vLLM) through the standard library, so local models need nothing extra.
- ScriptedProvider: fixed replies, for tests.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    stopped: str = ""  # why the model stopped, when it is not the normal end of a turn


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    name: str
    model: str
    remote: bool  # whether the design leaves this computer

    def add_user(self, text: str) -> None: ...

    def step(self, system: str, tools: list[ToolSpec]) -> Reply: ...

    def add_tool_results(self, results: list[tuple[ToolCall, str, bool]]) -> None: ...

    def reset(self) -> None: ...


class AnthropicProvider:
    """Claude, with adaptive thinking, prompt caching of the growing conversation, and
    server-side fallback when a request is declined."""

    name = "anthropic"
    remote = True

    def __init__(self, model: str = DEFAULT_CLAUDE_MODEL, effort: str = "high",
                 api_key: str | None = None) -> None:  # fmt: skip
        try:
            import anthropic
        except ImportError as exc:
            raise ProviderError("the Claude provider needs the anthropic package: "
                                "pip install 'musubi[agent]'") from exc  # fmt: skip
        self.model = model
        self.effort = effort
        # With no key given the SDK finds credentials itself (ANTHROPIC_API_KEY,
        # ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile).
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.messages: list[dict] = []

    def reset(self) -> None:
        self.messages.clear()

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self, system: str, tools: list[ToolSpec]) -> Reply:
        import anthropic

        specs = [{"name": t.name, "description": t.description, "input_schema": t.schema}
                 for t in tools]  # fmt: skip
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                tools=specs,
                messages=self.messages,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},  # caches tools, system and history
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # a declined request is retried on a fallback model
            )
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Claude rejected the credentials: set ANTHROPIC_API_KEY or "
                                "run `ant auth login`") from exc  # fmt: skip
        except anthropic.RateLimitError as exc:
            raise ProviderError("Claude rate limit reached; wait a moment and ask again") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("could not reach the Claude API") from exc
        # Keep the content exactly as returned: thinking and fallback blocks go back
        # unchanged on the next request.
        self.messages.append({"role": "assistant", "content": response.content})
        reply = Reply(input_tokens=response.usage.input_tokens,
                      output_tokens=response.usage.output_tokens)  # fmt: skip
        for block in response.content:
            if block.type == "text":
                reply.text += block.text
            elif block.type == "tool_use":
                reply.tool_calls.append(ToolCall(block.id, block.name, dict(block.input)))
        if response.stop_reason == "refusal":
            reply.stopped = "the model declined this request"
            reply.tool_calls = []
        elif response.stop_reason == "max_tokens":
            reply.stopped = "the reply hit its length limit"
            reply.tool_calls = []  # a cut-off tool call may have incomplete arguments
        return reply

    def add_tool_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": text, "is_error": err}
            for call, text, err in results]})  # fmt: skip


class OpenAIProvider:
    """An OpenAI-compatible /chat/completions endpoint, e.g. Ollama at
    http://localhost:11434/v1."""

    name = "openai"

    def __init__(self, model: str, base_url: str = "http://localhost:11434/v1",
                 api_key: str | None = None) -> None:  # fmt: skip
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.remote = not any(h in self.base_url for h in ("localhost", "127.0.0.1"))
        self.messages: list[dict] = []

    def reset(self) -> None:
        self.messages.clear()

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self, system: str, tools: list[ToolSpec]) -> Reply:
        body = {"model": self.model,
                "messages": [{"role": "system", "content": system}, *self.messages],
                "tools": [{"type": "function", "function": {"name": t.name,
                           "description": t.description, "parameters": t.schema}}
                          for t in tools]}  # fmt: skip
        req = urllib.request.Request(f"{self.base_url}/chat/completions",
                                     data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {self.api_key}"}
                                                 if self.api_key else {})})  # fmt: skip
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                data = json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ProviderError(f"{self.base_url}: {exc}") from exc
        msg = data["choices"][0]["message"]
        self.messages.append({k: v for k, v in msg.items() if k in ("role", "content",
                                                                    "tool_calls")})
        reply = Reply(text=msg.get("content") or "",
                      input_tokens=data.get("usage", {}).get("prompt_tokens", 0),
                      output_tokens=data.get("usage", {}).get("completion_tokens", 0))
        for call in msg.get("tool_calls") or []:
            fn = call["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {"_unparsed": fn.get("arguments", "")}
            reply.tool_calls.append(ToolCall(call["id"], fn["name"], args))
        return reply

    def add_tool_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        for call, text, _ in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": text})


class ScriptedProvider:
    """Replays replies in order: for tests."""

    name = "scripted"
    model = "scripted"
    remote = False

    def __init__(self, replies: list[Reply]) -> None:
        self.replies = list(replies)
        self.seen: list[Any] = []

    def reset(self) -> None:
        self.seen.clear()

    def add_user(self, text: str) -> None:
        self.seen.append(("user", text))

    def step(self, system: str, tools: list[ToolSpec]) -> Reply:
        if not self.replies:
            return Reply(text="(no more scripted replies)")
        return self.replies.pop(0)

    def add_tool_results(self, results) -> None:
        self.seen.append(("tools", [(c.name, text, err) for c, text, err in results]))
