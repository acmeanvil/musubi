"""The neutral events the page shows. Connectors emit only these, never protocol types.

Every event is a JSON-ready dict with a "type":

    status      {state: connecting|ready|busy|disconnected, agent: {id, name}, detail}
    user        {text}                       a prompt (the hub emits it when one is sent)
    text        {text}                       a chunk of the agent's reply
    thought     {text}                       a chunk of its reasoning
    tool        {id, title?, kind?, status?, output?, approved?}   create or update a
                tool call; approved: "auto" when the window's approvals allowed it;
                kind: read|edit|delete|move|search|execute|think|fetch|other
                status: pending|running|done|failed
                output: [{type: text, text} | {type: diff, path, old, new} |
                         {type: terminal, text}]   (replaces any earlier output)
    plan        {items: [{content, status: pending|active|done}]}
    usage       {used, size, totals?: {model, input, output, cache_read, cache_write,
                 requests, cost?: [amount, currency]}}
    permission  {id, title, options: [{id, label, kind: allow_once|allow_always|
                 reject_once|reject_always}]}
    permission_done {id}
    options     {options: [{id, name, category: model|mode|other, current,
                 choices: [{value, name, description?, group?}]}]}
    notice      {text, level: muted|warning|danger}
    turn_end    {reason: end_turn|max_tokens|max_turns|refusal|cancelled|error}
    clear       {}                           a new conversation: empty the transcript
    approvals   {mode: ask|conversation|always, allowed: [kinds of step]}   (the hub's)
"""

from __future__ import annotations

from typing import Any

Event = dict[str, Any]


def status(state: str, agent: dict | None = None, detail: str = "") -> Event:
    return {"type": "status", "state": state, "agent": agent or {}, "detail": detail}


def user(text: str) -> Event:
    return {"type": "user", "text": text}


def text(chunk: str) -> Event:
    return {"type": "text", "text": chunk}


def thought(chunk: str) -> Event:
    return {"type": "thought", "text": chunk}


def tool(id: str, *, title: str | None = None, kind: str | None = None,
         status: str | None = None, output: list[dict] | None = None,
         approved: str | None = None) -> Event:  # fmt: skip
    ev: Event = {"type": "tool", "id": id}
    for key, value in (("title", title), ("kind", kind), ("status", status),
                       ("output", output), ("approved", approved)):  # fmt: skip
        if value is not None:
            ev[key] = value
    return ev


def out_text(body: str) -> dict:
    return {"type": "text", "text": body}


def out_diff(path: str, old: str | None, new: str) -> dict:
    return {"type": "diff", "path": path, "old": old, "new": new}


def out_terminal(body: str) -> dict:
    return {"type": "terminal", "text": body}


def plan(items: list[dict]) -> Event:
    return {"type": "plan", "items": items}


def usage(used: int, size: int = 0, totals: dict | None = None) -> Event:
    ev: Event = {"type": "usage", "used": used, "size": size}
    if totals:
        ev["totals"] = totals
    return ev


def permission(id: str, title: str, options: list[dict]) -> Event:
    return {"type": "permission", "id": id, "title": title, "options": options}


def permission_done(id: str) -> Event:
    return {"type": "permission_done", "id": id}


def options(opts: list[dict]) -> Event:
    return {"type": "options", "options": opts}


def option(id: str, name: str, category: str, current: str, choices: list[dict]) -> dict:
    return {"id": id, "name": name, "category": category, "current": current,
            "choices": choices}  # fmt: skip


def choice(value: str, name: str, description: str = "", group: str = "") -> dict:
    c = {"value": value, "name": name}
    if description:
        c["description"] = description
    if group:
        c["group"] = group
    return c


def notice(body: str, level: str = "muted") -> Event:
    return {"type": "notice", "text": body, "level": level}


def turn_end(reason: str = "end_turn") -> Event:
    return {"type": "turn_end", "reason": reason}


_READS = ("outline", "get_design", "history", "schema", "skills_list", "skill_read",
          "symbol_info", "footprint_info", "proposals", "preview")  # fmt: skip
_RUNS = ("run_erc", "run_drc", "autoroute", "auto_place", "export", "reload_in_kicad")


def musubi_kind(name: str) -> str:
    """The kind of one of musubi's MCP tools, for the tool card."""
    name = name.removeprefix("mcp__musubi__")
    if name.startswith("search_"):
        return "search"
    if name in _READS:
        return "read"
    if name in _RUNS:
        return "execute"
    if name == "remove_component":
        return "delete"
    return "edit"  # submit, add_component, connect, generate_*, set_board, place, ...


def brief(value: Any, limit: int = 80) -> str:
    """A one-line summary of tool arguments, for a card title."""
    if isinstance(value, dict):
        for key in ("command", "file_path", "path", "pattern", "query", "url", "ref",
                    "symbol", "net", "description", "kind", "what"):  # fmt: skip
            if isinstance(value.get(key), str) and value[key]:
                value = value[key]
                break
        else:
            value = ", ".join(f"{k}={v}" for k, v in value.items() if not isinstance(v, (dict,
                              list)))  # fmt: skip
    line = " ".join(str(value).split())
    return line if len(line) <= limit else line[: limit - 1] + "…"
