"""The built-in agent: a model, musubi's MCP tools called in-process, and the user.

It acts as Actor("agent", "built-in"), so the design's autonomy level applies to it
exactly as to an outside agent, and the history records its changes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from musubi.agent.mcp import INSTRUCTIONS, build_server
from musubi.agent.providers import Provider, ToolCall, ToolSpec

NAME = "built-in"
MAX_ROUNDS = 40
MAX_TOOL_CHARS = 12000


def system_prompt() -> str:
    from musubi.agent.skills import catalog

    return (INSTRUCTIONS + "\nYou are musubi's built-in assistant, working in the user's "
            "terminal or KiCad. Move the design forward step by step: do the work, then say "
            "briefly what you did, what you assumed, and what the user should decide next. "
            "Give values with units. Do not invent results.\n\nSkills:\n" + catalog() + "\n")


@dataclass
class Event:
    kind: str  # "text", "tool_call", "tool_result", "error", "usage"
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


class Agent:
    def __init__(self, root: Path, provider: Provider, max_rounds: int = MAX_ROUNDS) -> None:
        self.root = Path(root)
        self.provider = provider
        self.server = build_server(self.root, NAME, outside=False,
                                   model=getattr(provider, "model", ""))  # fmt: skip
        self.max_rounds = max_rounds
        self.system = system_prompt()
        self.tools = [ToolSpec(t.name, t.description or "", t.input_schema)
                      for t in asyncio.run(self.server.list_tools())]  # fmt: skip
        self.tokens = {"input": 0, "output": 0}

    def ask(self, text: str, on_event: Callable[[Event], None] | None = None,
            should_stop: Callable[[], bool] | None = None) -> str:  # fmt: skip
        """Work on a request until the model ends its turn. `should_stop` is checked
        before each request to the model, so a stop takes effect after the current step."""
        emit = on_event or (lambda e: None)
        stop = should_stop or (lambda: False)
        self.provider.add_user(text)
        answer = ""
        for _ in range(self.max_rounds):
            if stop():
                emit(Event("usage", data=dict(self.tokens)))
                return answer
            reply = self.provider.step(self.system, self.tools)
            self.tokens["input"] += reply.input_tokens
            self.tokens["output"] += reply.output_tokens
            self.tokens["requests"] = self.tokens.get("requests", 0) + 1
            if reply.text:
                answer = reply.text
                emit(Event("text", reply.text))
            if reply.stopped:
                emit(Event("error", f"({reply.stopped})"))
            if not reply.tool_calls:
                emit(Event("usage", data=dict(self.tokens)))
                return answer
            results = []
            for call in reply.tool_calls:
                emit(Event("tool_call", call.name, {"arguments": call.arguments}))
                content, is_error = self._call(call)
                emit(Event("error" if is_error else "tool_result", content[:400],
                           {"name": call.name}))  # fmt: skip
                results.append((call, content, is_error))
            self.provider.add_tool_results(results)  # all results in one message
        note = f"(stopped after {self.max_rounds} tool rounds; ask again to continue)"
        emit(Event("error", note))
        return answer or note

    def reset(self) -> None:
        self.provider.reset()

    def _call(self, call: ToolCall) -> tuple[str, bool]:
        if "_unparsed" in call.arguments:
            return f"the arguments were not valid JSON: {call.arguments['_unparsed'][:200]}", True
        try:
            result = asyncio.run(self.server.call_tool(call.name, call.arguments))
        except ToolError as exc:
            return str(exc).removeprefix(f"Error executing tool {call.name}: "), True
        except Exception as exc:  # noqa: BLE001 - unknown tool or bad arguments
            return f"{type(exc).__name__}: {exc}", True
        texts = [b.text for b in result.content if b.type == "text"]
        if not texts and result.structured_content is not None:
            texts.append(json.dumps(result.structured_content.get("result",
                                                                  result.structured_content)))
        text = "\n".join(texts)
        if len(text) > MAX_TOOL_CHARS:
            cut = len(text) - MAX_TOOL_CHARS
            text = text[:MAX_TOOL_CHARS] + f"\n... ({cut} more characters cut)"
        return text, bool(result.is_error)
