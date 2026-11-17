"""The window's HTTP routes, added to musubi's MCP server (localhost only).

    GET  /ui                  the page
    GET  /ui/api/info         the project, the agents on offer, the current agent
    GET  /ui/api/events       the event log as server-sent events (resumes at Last-Event-ID)
    POST /ui/api/prompt       {text}
    POST /ui/api/cancel
    POST /ui/api/permission   {id, option}       option null cancels
    POST /ui/api/option       {id, value}
    POST /ui/api/agent        {id}               switch agent (and make it the default)
    POST /ui/api/approvals    {mode?: ask|conversation|always, clear?: true}
    POST /ui/api/new                             a new conversation with the same agent
    POST /ui/api/settings     {anthropic_key?, local_servers?}

Each request must carry the server's token (?t=, made fresh at every start) and a
localhost Host header. The token keeps other web pages from driving the agent; the
Host check stops DNS-rebinding pages from reading it.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from musubi.window.catalog import store_secret
from musubi.window.hub import Hub

PAGE = Path(__file__).parent / "static" / "index.html"
KEEPALIVE = 15  # seconds between comments on an idle event stream


def add_routes(server, hub: Hub, port: int, token: str | None = None) -> str:
    """Add the routes to an MCPServer; returns the page's URL (with its token)."""
    token = token or secrets.token_urlsafe(24)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def allowed(request: Request) -> bool:
        return (request.headers.get("host") in hosts
                and secrets.compare_digest(request.query_params.get("t", ""), token))  # fmt: skip

    def route(path: str, methods: list[str]):
        def wrap(fn):
            async def handler(request: Request) -> Response:
                if not allowed(request):
                    return JSONResponse({"error": "forbidden"}, status_code=403)
                return await fn(request)

            server.custom_route(path, methods=methods, include_in_schema=False)(handler)
            return fn

        return wrap

    async def body(request: Request) -> dict:
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def ok() -> JSONResponse:
        return JSONResponse({"ok": True})

    @route("/ui", ["GET"])
    async def page(request):
        return HTMLResponse(PAGE.read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-store"})  # fmt: skip

    @route("/ui/api/info", ["GET"])
    async def info(request):
        hub.ensure_started()
        return JSONResponse(hub.info())

    @route("/ui/api/events", ["GET"])
    async def events(request):
        hub.ensure_started()
        try:
            start = int(request.headers.get("last-event-id", "-1")) + 1
        except ValueError:
            start = 0
        flag = (asyncio.get_running_loop(), asyncio.Event())

        async def stream():
            seq = start
            try:
                yield "retry: 1500\n\n"
                while True:
                    batch = hub.since(seq, flag)
                    for event in batch:
                        yield f"id: {event['seq']}\ndata: {json.dumps(event)}\n\n"
                        seq = event["seq"] + 1
                    if batch:
                        continue
                    try:
                        await asyncio.wait_for(flag[1].wait(), KEEPALIVE)
                    except TimeoutError:
                        if await request.is_disconnected():
                            return
                        yield ": idle\n\n"
            finally:
                hub.forget(flag)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})  # fmt: skip

    @route("/ui/api/prompt", ["POST"])
    async def prompt(request):
        text = str((await body(request)).get("text", "")).strip()
        if not text:
            return JSONResponse({"error": "empty prompt"}, status_code=400)
        why = hub.prompt(text)
        return JSONResponse({"error": why}, status_code=409) if why else ok()

    @route("/ui/api/cancel", ["POST"])
    async def cancel(request):
        hub.cancel()
        return ok()

    @route("/ui/api/permission", ["POST"])
    async def permission(request):
        data = await body(request)
        hub.answer(str(data.get("id", "")), data.get("option"))
        return ok()

    @route("/ui/api/option", ["POST"])
    async def option(request):
        data = await body(request)
        hub.set_option(str(data.get("id", "")), str(data.get("value", "")))
        return ok()

    @route("/ui/api/agent", ["POST"])
    async def agent(request):
        hub.switch(str((await body(request)).get("id", "")))
        return ok()

    @route("/ui/api/approvals", ["POST"])
    async def approvals(request):
        data = await body(request)
        try:
            hub.set_approvals(data.get("mode") or None, clear=bool(data.get("clear")))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return ok()

    @route("/ui/api/new", ["POST"])
    async def new(request):
        hub.new_conversation()
        return ok()

    @route("/ui/api/settings", ["POST"])
    async def settings(request):
        data = await body(request)
        if "anthropic_key" in data:
            try:
                store_secret("ANTHROPIC_API_KEY", str(data["anthropic_key"]).strip())
            except Exception as exc:  # noqa: BLE001 - no keyring backend: say so
                return JSONResponse({"error": f"the key was not stored: {exc}"},
                                    status_code=500)  # fmt: skip
        if isinstance(data.get("local_servers"), list):
            hub.settings.local_servers = [str(u).strip() for u in data["local_servers"]
                                          if str(u).strip()]  # fmt: skip
        return ok()

    return f"http://127.0.0.1:{port}/ui?t={token}"
