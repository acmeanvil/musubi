# Musubi

AI design agent for KiCad (see README.md). Python 3.11+ (KiCad 10 bundles 3.11).

- Build the KiCad package: `.venv/Scripts/python scripts/build_package.py` (zip in `dist/`;
  `plugin/requirements.txt` must match pyproject's dependencies plus the `kicad` and
  `agent` extras).
- Run tests: `.venv/Scripts/python -m pytest -q` (KiCad 10 is installed at
  `C:\Program Files\KiCad\10.0`; the first library index build takes about a minute
  and is cached in `%LOCALAPPDATA%\musubi`).
- Every design change goes through `musubi.design.session.Session.submit` as a
  command (`musubi.design.commands`). Never write `design.json` from a tool directly.
- New MCP tools go in `musubi/agent/mcp.py`. Wrap them with `@guarded` so a
  `MusubiError` reaches the agent as `{code, message, details}`. When a feature changes
  what an agent does, add or update a skill in `musubi/agent/skills/` (tests check that
  the skills only name real tools).
- KiCad files are written in the KiCad 9 format (sch 20250114, pcb 20241229); KiCad 10
  upgrades them on load. Boards are re-saved through pcbnew
  (`kicad/pcbnew_tasks.py`, run in KiCad's own Python), which also validates them.
- `pcbnew_tasks.py` must stay standalone: it imports nothing from musubi.
- The mcp package is 2.x: `from mcp.server.mcpserver import MCPServer`.
- The agent window (`musubi/window/`) follows looking_glass: connectors turn each
  agent's protocol into the neutral events in `window/events.py`, and the page
  (`window/static/index.html`, no external scripts) only ever sees those. A new agent
  protocol is a new connector, not a page change. Connector tests run against scripted
  fakes in `tests/fakes/`, never a real agent.
- The page's routes need the server's token and a localhost Host header; keep both
  checks on any route added to `window/routes.py`.
- Code that KiCad's Python runs must parse on 3.11: no line breaks inside f-string
  braces. Check with KiCad's venv: `python -m compileall -q src/musubi`.