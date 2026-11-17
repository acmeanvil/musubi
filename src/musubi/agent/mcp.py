"""Musubi's MCP server: the design's command layer and KiCad pipeline, for AI agents.

    musubi mcp PROJECT                 stdio, for Claude Code / Claude Desktop
    musubi serve PROJECT [--port N]    streamable HTTP on 127.0.0.1:47263 (the KiCad plugin)

Every change goes through musubi.design.session.Session as Actor("agent", <client>),
so the design's autonomy level decides whether it is refused, proposed or applied,
and the history records it. The built-in agent (musubi.agent.agent) calls the same
tools in-process.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from musubi import pipeline
from musubi.design import checks
from musubi.design.commands import command_schema
from musubi.design.session import Actor, Session
from musubi.errors import MusubiError
from musubi.kicad import library

INSTRUCTIONS = """\
You are designing an electronic circuit and its PCB in KiCad with the user, through
musubi. The design (goals, components, nets, board, placements) is the source of
truth; KiCad files are generated from it.

Start with `outline`: it shows the design, its problems and the next step. The usual
order is: goals -> components and nets -> schematic (ERC) -> board and placement ->
PCB (DRC) -> routing -> fabrication outputs. Each stage has a skill: read it with
`skill_read` before working in that stage.

Parts come from KiCad's libraries by id ("Device:R", "Resistor_SMD:R_0603_1608Metric");
find them with `search_symbols` / `search_footprints` and check pins with
`symbol_info` rather than guessing. Pins are "REF.NUMBER" or "REF.NAME".
Change the design with the specific tools or `submit` (a list of commands applied all
or none). The design's autonomy decides what happens: "advise" refuses changes,
"propose" records them for the user to accept, "act" applies them. Errors carry a
`code` and `details`. Record decisions with `add_note`. Never claim a board is
finished without a clean `run_drc`.
"""


def _fmt_pin(pin: str, d) -> str:
    ref, number = pin.split(".", 1)
    try:
        sym = library.symbol(d.component(ref).symbol)
        name = next((p.name for p in sym.pins if p.number == number), "")
    except MusubiError:
        name = ""
    return f"{pin}({name})" if name and name not in ("~", number) else pin


def outline_text(root: Path) -> str:
    s = Session(root)
    d = s.design
    st = pipeline.stage(root)
    lines = [f"Design '{d.name}' (autonomy: {d.agent.autonomy}) - next step: {st['next']}"]
    lines.append("Goals: " + ("; ".join(d.goals) if d.goals else "(none yet)"))
    if d.requirements:
        lines.append("Requirements: " + "; ".join(d.requirements))
    b = d.board
    lines.append(f"Board: {b.width_mm:g} x {b.height_mm:g} mm, {b.layers} layers; net classes: "
                 + ", ".join(f"{c.name}({c.track_width_mm:g}mm)" for c in b.net_classes))
    lines.append(f"Components ({len(d.components)}):")
    for c in d.components:
        pl = d.placements.get(c.ref)
        where = f" @ ({pl.x:g}, {pl.y:g}) {pl.rotation:g}deg{' locked' if pl.locked else ''}" \
            if pl else ""  # fmt: skip
        lines.append(f"  {c.ref} {c.symbol} '{c.value}' [{c.footprint or 'no footprint'}]{where}"
                     + (f" - {c.description}" if c.description else ""))
    lines.append(f"Nets ({len(d.nets)}):")
    for n in d.nets:
        cls = f" [{n.net_class}]" if n.net_class != "Default" else ""
        lines.append(f"  {n.name}{cls}: " + " ".join(_fmt_pin(p, d) for p in n.pins))
    if d.no_connects:
        lines.append("No-connect: " + " ".join(d.no_connects))
    if d.notes:
        lines.append("Notes:")
        lines += [f"  - {x}" for x in d.notes]
    lines.append("Files: " + (", ".join(Path(f).name for f in st["files"].values()) or "none"))
    probs = checks.problems(d)
    lines.append("Problems: " + ("none" if not probs else ""))
    for p in probs:
        extra = p.get("pins") or p.get("refs")
        lines.append(f"  [{p['severity']}] {p['message']}" + (f": {' '.join(extra)}" if extra else ""))
    return "\n".join(lines)


def build_server(root: Path, client: str = "mcp-client", *, outside: bool = True,
                 model: str = "") -> MCPServer:  # fmt: skip
    root = Path(root)
    actor = Actor("agent", client, model=model)

    def session() -> Session:
        s = Session(root)
        if outside and s.design.agent.mcp == "off":
            raise MusubiError("MCP access is off for this design", code="not_allowed")
        return s

    def may_write() -> None:
        if session().design.agent.autonomy == "advise":
            raise MusubiError("this design is in advise mode: describe the change instead",
                              code="not_allowed")  # fmt: skip

    def guarded(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except MusubiError as exc:
                raise ToolError(json.dumps(exc.to_dict())) from None
            except ValueError as exc:  # pydantic validation of commands
                raise ToolError(json.dumps({"code": "invalid", "message": str(exc)[:2000]})) \
                    from None  # fmt: skip

        return wrapper

    def submit_one(op: str, rationale: str = "", **fields) -> dict:
        cmd = {"op": op, **{k: v for k, v in fields.items() if v is not None}}
        return session().submit([cmd], actor, rationale)

    server = MCPServer(name="musubi", instructions=INSTRUCTIONS)
    tool = server.tool

    # --- skills ---------------------------------------------------------------------------

    @tool(description="The skills: one line each saying when to read it with `skill_read`.")
    def skills_list() -> dict[str, Any]:
        from musubi.agent.skills import skills

        return {"skills": [{"name": s.name, "when": s.description} for s in skills().values()]}

    @tool(description="One skill's how-to: steps, tools and usual mistakes for a stage.")
    def skill_read(name: str) -> dict[str, Any]:
        from musubi.agent.skills import read

        try:
            return {"skill": read(name)}
        except KeyError as exc:
            raise ToolError(json.dumps({"code": "not_found", "message": exc.args[0]})) from None

    # --- reading the design ---------------------------------------------------------------

    @tool(name="outline", description="The design as compact text: goals, parts, nets, board, "
          "notes, problems and the next step. Start here.")  # fmt: skip
    @guarded
    def outline_tool() -> str:
        session()
        return outline_text(root)

    @tool(description="The design's full data (JSON).")
    @guarded
    def get_design() -> dict[str, Any]:
        return session().design.model_dump(mode="json")

    @tool(description="Recent changes: who, what and why.")
    @guarded
    def history(last: int = 20) -> dict[str, Any]:
        return {"history": session().store.history(last)}

    @tool(description='JSON schema of the commands `submit` and `preview` accept.')
    def schema() -> dict[str, Any]:
        return command_schema()

    # --- libraries -------------------------------------------------------------------------

    @tool(description="Search KiCad's symbol libraries by words (all must match), e.g. "
          "'LDO 3.3V', 'ATmega328', 'USB C receptacle'.")  # fmt: skip
    @guarded
    def search_symbols(query: str, limit: int = 15) -> dict[str, Any]:
        return {"symbols": [{"lib_id": e.lib_id, "description": e.description,
                             "footprint": e.footprint} for e in library.search_symbols(query, limit)]}

    @tool(description="A symbol's pins (number, name, type), units, reference prefix and "
          "default footprint.")  # fmt: skip
    @guarded
    def symbol_info(lib_id: str) -> dict[str, Any]:
        return library.symbol(lib_id).summary()

    @tool(description="Search KiCad's footprint libraries, e.g. '0805 capacitor', 'SOIC-8', "
          "'USB C'.")  # fmt: skip
    @guarded
    def search_footprints(query: str, limit: int = 15) -> dict[str, Any]:
        return {"footprints": [{"lib_id": e.lib_id, "description": e.description}
                               for e in library.search_footprints(query, limit)]}

    @tool(description="A footprint's pads and courtyard size (mm).")
    @guarded
    def footprint_info(lib_id: str) -> dict[str, Any]:
        return library.footprint(lib_id).summary()

    # --- changing the design ----------------------------------------------------------------

    @tool(description="Apply a list of commands all or none (see `schema`). Each is an object "
          "with `op` and its fields, e.g. {\"op\": \"connect\", \"net\": \"GND\", \"pins\": "
          "[\"U1.GND\", \"C1.2\"]}. `rationale` says why, for the history.")  # fmt: skip
    @guarded
    def submit(commands: list[dict[str, Any]], rationale: str = "") -> dict[str, Any]:
        return session().submit(commands, actor, rationale)

    @tool(description="What `submit` would change, without changing anything.")
    @guarded
    def preview(commands: list[dict[str, Any]]) -> dict[str, Any]:
        return session().preview(commands)

    @tool(description="Record the design's goals and requirements (limits, rules, standards).")
    @guarded
    def set_goals(goals: list[str] | None = None, requirements: list[str] | None = None,
                  replace: bool = False, rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("set_goals", rationale, goals=goals or [],
                          requirements=requirements or [], replace=replace)  # fmt: skip

    @tool(description="Add a part by library symbol id. `ref` defaults to the next free one; "
          "`footprint` to the symbol's own.")  # fmt: skip
    @guarded
    def add_component(symbol: str, value: str = "", footprint: str = "", ref: str | None = None,
                      description: str = "", rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("add_component", rationale, symbol=symbol, value=value,
                          footprint=footprint, ref=ref, description=description)  # fmt: skip

    @tool(description="Change a part's value, footprint, symbol, description, fields, DNP flag "
          "or reference (`new_ref`).")  # fmt: skip
    @guarded
    def update_component(ref: str, value: str | None = None, footprint: str | None = None,
                         symbol: str | None = None, description: str | None = None,
                         fields: dict[str, str] | None = None, dnp: bool | None = None,
                         new_ref: str | None = None, rationale: str = "") -> dict[str, Any]:
        return submit_one("update_component", rationale, ref=ref, value=value,
                          footprint=footprint, symbol=symbol, description=description,
                          fields=fields, dnp=dnp, new_ref=new_ref)  # fmt: skip

    @tool(description="Remove a part with its connections and placement.")
    @guarded
    def remove_component(ref: str, rationale: str = "") -> dict[str, Any]:
        return submit_one("remove_component", rationale, ref=ref)

    @tool(description="Join pins ('R1.1', 'U1.VCC') into a net, created if new. "
          "`net_class` assigns the net to a board net class.")  # fmt: skip
    @guarded
    def connect(net: str, pins: list[str], net_class: str | None = None,
                rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("connect", rationale, net=net, pins=pins, net_class=net_class)

    @tool(description="Take pins off their nets; with only `net`, delete that net.")
    @guarded
    def disconnect(net: str | None = None, pins: list[str] | None = None,
                   rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("disconnect", rationale, net=net, pins=pins or [])

    @tool(description="Mark pins as intentionally unconnected.")
    @guarded
    def mark_no_connect(pins: list[str], rationale: str = "") -> dict[str, Any]:
        return submit_one("mark_no_connect", rationale, pins=pins)

    @tool(description="Board outline (mm), copper layers (2 or 4), thickness and net classes "
          "([{name, track_width_mm, clearance_mm, via_diameter_mm, via_drill_mm}]).")
    @guarded
    def set_board(width_mm: float | None = None, height_mm: float | None = None,
                  layers: int | None = None, thickness_mm: float | None = None,
                  net_classes: list[dict[str, Any]] | None = None,
                  rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("set_board", rationale, width_mm=width_mm, height_mm=height_mm,
                          layers=layers, thickness_mm=thickness_mm, net_classes=net_classes)

    @tool(description="Place a footprint: x, y in mm from the board's top-left corner (y down), "
          "rotation in degrees. `locked` keeps auto placement from moving it.")  # fmt: skip
    @guarded
    def place(ref: str, x: float, y: float, rotation: float = 0.0, locked: bool = False,
              rationale: str = "") -> dict[str, Any]:  # fmt: skip
        return submit_one("place", rationale, ref=ref, x=x, y=y, rotation=rotation,
                          locked=locked)  # fmt: skip

    @tool(description="Record a decision, assumption or open question in the design.")
    @guarded
    def add_note(text: str) -> dict[str, Any]:
        return submit_one("add_note", "", text=text)

    @tool(description="Changes waiting for the user's acceptance (autonomy 'propose').")
    @guarded
    def proposals() -> dict[str, Any]:
        return {"proposals": session().proposals()}

    # --- KiCad ------------------------------------------------------------------------------

    @tool(description="Write the .kicad_sch from the design and run ERC. `overwrite` replaces "
          "a schematic edited outside musubi (a backup is kept).")  # fmt: skip
    @guarded
    def generate_schematic(overwrite: bool = False) -> dict[str, Any]:
        may_write()
        return pipeline.generate_schematic(root, overwrite=overwrite)

    @tool(description="KiCad's electrical rules check on the schematic, summarised.")
    @guarded
    def run_erc() -> dict[str, Any]:
        session()
        return pipeline.run_erc(root)

    @tool(description="Place unlocked parts automatically (connected parts together, "
          "connectors at edges). `only` limits it to some refs.")  # fmt: skip
    @guarded
    def auto_place(only: list[str] | None = None, clearance_mm: float = 0.5) -> dict[str, Any]:
        session()
        return pipeline.auto_place(root, actor, only=only, clearance=clearance_mm)

    @tool(description="Write the .kicad_pcb from the design: outline, nets, footprints at "
          "their placements.")  # fmt: skip
    @guarded
    def generate_pcb(overwrite: bool = False) -> dict[str, Any]:
        may_write()
        return pipeline.generate_pcb(root, overwrite=overwrite)

    @tool(description="Take footprint positions from the board file (moved by the user in "
          "KiCad) into the design.")  # fmt: skip
    @guarded
    def sync_from_pcb() -> dict[str, Any]:
        session()
        return pipeline.sync_from_pcb(root, actor)

    @tool(description="KiCad's design rules check with schematic parity, summarised; "
          "`unconnected` counts connections still to route.")  # fmt: skip
    @guarded
    def run_drc() -> dict[str, Any]:
        session()
        return pipeline.run_drc(root)

    @tool(description="Route the board with Freerouting, optionally pouring a ground net "
          "(e.g. 'GND') on the bottom layer first; then runs DRC.")  # fmt: skip
    @guarded
    def autoroute(passes: int = 100, ground_pour: str | None = None) -> dict[str, Any]:
        may_write()
        return pipeline.autoroute(root, passes=passes, ground_pour=ground_pour)

    @tool(description="Fabrication and review files into outputs/: 'gerbers', 'drill', 'pos', "
          "'bom', 'step', 'pcb_pdf', 'sch_pdf'.")  # fmt: skip
    @guarded
    def export(kind: str) -> dict[str, Any]:
        may_write()
        return pipeline.export(root, kind)

    @tool(description="Reload the schematic and board in a running KiCad from disk. Unsaved "
          "edits in KiCad are lost: ask the user first.")  # fmt: skip
    @guarded
    def reload_in_kicad() -> dict[str, Any]:
        from musubi.kicad import ipc

        return ipc.reload_documents()

    return server


def serve_stdio(root: Path, client: str = "mcp-client") -> None:
    build_server(root, client).run("stdio")


def serve_http(root: Path, port: int | None = None, client: str = "kicad-plugin") -> None:
    """Streamable HTTP on localhost only, at a fixed port (see musubi.agent.server_port)
    so an MCP client registers one URL for every project; port 0 picks a free one.

    GET /musubi says which project this server holds, so the plugin can tell its own
    server from another project's. The URL is also written to musubi/server.json.
    """
    import os
    import socket

    from starlette.responses import JSONResponse

    from musubi import __version__
    from musubi.agent import server_port

    port = server_port() if port is None else port
    with socket.socket() as sock:  # fail clearly, before the server starts, if it is taken
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise MusubiError(f"port {port} on 127.0.0.1 is in use; stop what holds it or set "
                              "MUSUBI_PORT to another port", code="port_in_use") from exc  # fmt: skip
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    server = build_server(root, client)
    from musubi.window.hub import Hub
    from musubi.window.routes import add_routes

    hub = Hub(root, url)
    ui = add_routes(server, hub, port)
    identity = {"project": str(Path(root).resolve()), "pid": os.getpid(), "url": url,
                "ui": ui, "version": __version__}  # fmt: skip
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @server.custom_route("/musubi", methods=["GET"], include_in_schema=False)
    async def whoami(request):  # starlette passes the request
        if request.headers.get("host") not in hosts:  # no DNS-rebinding reads of the token
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return JSONResponse(identity)

    info = Session(root).store.dir / "server.json"
    info.write_text(json.dumps({"url": url, "ui": ui, "pid": os.getpid()}), encoding="utf-8")
    try:
        server.run("streamable-http", host="127.0.0.1", port=port)
    finally:
        hub.close()
        info.unlink(missing_ok=True)
