"""musubi's command line.

    musubi init PROJECT [--name NAME]       start a design (in a KiCad project folder)
    musubi outline PROJECT                  the design, its problems and next step
    musubi chat PROJECT                     talk to the built-in agent
    musubi mcp PROJECT                      MCP server on stdio (Claude Code, Claude Desktop)
    musubi serve PROJECT [--port N]         MCP server over HTTP on 127.0.0.1:47263, with
                                            the agent window's page at /ui
    musubi window --url URL                 open the agent window
    musubi submit PROJECT FILE.json         apply commands as the user
    musubi generate PROJECT schematic|pcb   write KiCad files
    musubi place | route | erc | drc PROJECT
    musubi autonomy PROJECT advise|propose|act
    musubi proposals | accept ID | reject ID
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from musubi.errors import MusubiError


def _print(obj) -> None:
    print(obj if isinstance(obj, str) else json.dumps(obj, indent=2))


def _chat(root: Path, args) -> None:
    from musubi.agent.agent import Agent, Event
    from musubi.agent.providers import (
        DEFAULT_CLAUDE_MODEL,
        AnthropicProvider,
        OpenAIProvider,
        ProviderError,  # fmt: skip
    )

    provider_name = args.provider or os.environ.get("MUSUBI_PROVIDER", "anthropic")
    model = args.model or os.environ.get("MUSUBI_MODEL")
    try:
        if provider_name == "openai":
            provider = OpenAIProvider(model or "qwen3:8b",
                                      args.base_url or os.environ.get("MUSUBI_BASE_URL",
                                                                      "http://localhost:11434/v1"))
        else:
            provider = AnthropicProvider(model or DEFAULT_CLAUDE_MODEL, effort=args.effort)
    except ProviderError as exc:
        sys.exit(str(exc))
    agent = Agent(root, provider)
    where = "leaves this computer" if provider.remote else "stays on this computer"
    print(f"musubi chat - {provider.name}:{provider.model} (the design {where}). "
          "Empty line or Ctrl+C to quit, /reset to start over.")

    def show(e: Event) -> None:
        if e.kind == "text":
            print(f"\n{e.text}\n")
        elif e.kind == "tool_call":
            print(f"  -> {e.text}({json.dumps(e.data.get('arguments', {}))[:160]})")
        elif e.kind == "error":
            print(f"  !! {e.text[:300]}")

    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            break
        if text == "/reset":
            agent.reset()
            continue
        try:
            agent.ask(text, show)
        except ProviderError as exc:
            print(f"  !! {exc}")
        except KeyboardInterrupt:
            print("  (interrupted)")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="musubi", description="AI design agent for KiCad")
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, help_):
        c = sub.add_parser(name, help=help_)
        c.add_argument("project", type=Path, help="the KiCad project folder")
        return c

    cmd("init", "start a design").add_argument("--name")
    cmd("outline", "show the design")
    c = cmd("chat", "talk to the built-in agent")
    c.add_argument("--provider", choices=["anthropic", "openai"])
    c.add_argument("--model")
    c.add_argument("--base-url")
    c.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    cmd("mcp", "MCP server on stdio").add_argument("--client", default="mcp-client")
    cmd("serve", "MCP server over HTTP on localhost").add_argument(
        "--port", type=int, default=None, help="default: MUSUBI_PORT or 47263; 0 for any free port")
    cmd("submit", "apply commands from a JSON file as the user").add_argument("file", type=Path)
    c = cmd("generate", "write KiCad files")
    c.add_argument("what", choices=["schematic", "pcb"])
    c.add_argument("--overwrite", action="store_true")
    cmd("place", "automatic placement")
    cmd("route", "autoroute with Freerouting").add_argument("--ground", help="net to pour, e.g. GND")
    cmd("erc", "electrical rules check")
    cmd("drc", "design rules check")
    cmd("autonomy", "what agents may do").add_argument("level", choices=["advise", "propose", "act"])
    cmd("mcp-access", "allow outside agents").add_argument("level", choices=["off", "local"])
    cmd("proposals", "changes waiting for you")
    cmd("accept", "accept a proposal").add_argument("id")
    cmd("reject", "reject a proposal").add_argument("id")
    w = sub.add_parser("window", help="open the agent window of a running server")
    w.add_argument("--url", required=True, help="the page's address (from musubi/server.json)")
    w.add_argument("--title", default="Musubi")
    w.add_argument("--icon", help="a PNG for the window and taskbar")
    args = p.parse_args(argv)
    if args.cmd == "window":
        from musubi.window.app import open_window

        open_window(args.url, args.title, args.icon)
        return
    root: Path = args.project

    from musubi import pipeline
    from musubi.design.session import USER, Session, init_project

    try:
        if args.cmd == "init":
            d = init_project(root, args.name)
            _print(f"created design '{d.name}' in {root / 'musubi'}")
        elif args.cmd == "outline":
            from musubi.agent.mcp import outline_text

            _print(outline_text(root))
        elif args.cmd == "chat":
            _chat(root, args)
        elif args.cmd == "mcp":
            from musubi.agent.mcp import serve_stdio

            serve_stdio(root, args.client)
        elif args.cmd == "serve":
            from musubi.agent.mcp import serve_http

            serve_http(root, args.port)
        elif args.cmd == "submit":
            commands = json.loads(args.file.read_text(encoding="utf-8"))
            _print(Session(root).submit(commands, USER, f"from {args.file.name}"))
        elif args.cmd == "generate":
            fn = pipeline.generate_schematic if args.what == "schematic" else pipeline.generate_pcb
            _print(fn(root, overwrite=args.overwrite))
        elif args.cmd == "place":
            _print(pipeline.auto_place(root, USER))
        elif args.cmd == "route":
            _print(pipeline.autoroute(root, ground_pour=args.ground))
        elif args.cmd == "erc":
            _print(pipeline.run_erc(root))
        elif args.cmd == "drc":
            _print(pipeline.run_drc(root))
        elif args.cmd in ("autonomy", "mcp-access"):
            s = Session(root)
            d = s.design
            key = "autonomy" if args.cmd == "autonomy" else "mcp"
            setattr(d.agent, key, args.level)
            s.store.save(d)
            s.store.log({"actor": USER.to_dict(), "changes": [f"{key} set to {args.level}"]})
            _print(f"{key}: {args.level}")
        elif args.cmd == "proposals":
            _print(Session(root).proposals())
        elif args.cmd == "accept":
            _print(Session(root).accept(args.id))
        elif args.cmd == "reject":
            Session(root).reject(args.id)
            _print(f"rejected {args.id}")
    except MusubiError as exc:
        sys.exit(json.dumps(exc.to_dict(), indent=2))
