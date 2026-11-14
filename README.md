# Musubi

An AI design agent for KiCad. You describe what a board must do and which parts
matter; an agent works through musubi's MCP tools to capture the requirements, pick
parts from KiCad's libraries, wire the schematic, lay out and route the PCB, and
check it with KiCad's own ERC and DRC.

```
 KiCad (plugin button) ──starts──▶ musubi MCP server ◀── Claude Code / Desktop / any MCP client
                                        │                ◀── musubi chat (built-in agent)
                                        ▼
                         musubi/design.json  (goals, parts, nets, board, placement)
                                        │ generate
                                        ▼
            .kicad_sch ──ERC──  .kicad_pcb ──DRC── Freerouting ── gerbers, BOM, pos
```

The **design** is the source of truth, and the KiCad files are generated from it.
Every change is a command submitted by an actor (the user or an agent). A design's
**autonomy** level decides what an agent's commands do:

| autonomy  | agent commands are…                                  |
|-----------|------------------------------------------------------|
| `advise`  | refused; the agent can only read and suggest         |
| `propose` | kept for you to `musubi accept` / `musubi reject`     |
| `act`     | applied (the default)                                |

Every applied change goes into `musubi/history.jsonl`, with who made it and why.
Musubi won't overwrite a schematic or board that you edited in KiCad unless the agent
passes `overwrite` (a backup is kept). `sync_from_pcb` pulls in footprints you moved.

## Install

Requires Python 3.11+ and KiCad 9 or 10 (for its libraries, `kicad-cli`, and `pcbnew`).

```sh
python -m venv .venv
.venv/Scripts/pip install -e ".[kicad,agent,dev]"   # Windows; .venv/bin/pip elsewhere
```

Autorouting also needs [Freerouting](https://github.com/freerouting/freerouting/releases).
On Windows, its installer is the simplest choice, because it brings its own Java, and
musubi finds `%LOCALAPPDATA%\freerouting\freerouting.exe` by itself. Otherwise, install
a Java runtime (any OpenJDK build, such as Eclipse Temurin) and the jar. Freerouting
2.5 needs Java 25. Set `MUSUBI_FREEROUTING_JAR` to the jar's path, or put it at
`~/.musubi/freerouting.jar`.

If KiCad isn't in its default location, set `MUSUBI_KICAD_DIR` to the install folder.
Extra symbol and footprint library folders go in `MUSUBI_SYMBOL_DIRS` and
`MUSUBI_FOOTPRINT_DIRS`.

## Use

### From KiCad

Build the package and install it with KiCad's Plugin and Content Manager:

```sh
python scripts/build_package.py         # writes dist/musubi-<version>-kicad.zip
```

1. In KiCad, open **Preferences → Plugins**. Turn on **Enable KiCad API**, and set the
   Python interpreter to KiCad's own (`C:\Program Files\KiCad\10.0\bin\pythonw.exe` on
   Windows).
2. Open **Plugin and Content Manager → Install from File…** and pick the zip.
3. Open a schematic or board. The first time, KiCad creates a Python environment for
   the plugin and installs its requirements (mcp, pydantic, kicad-python). This needs
   an internet connection and takes a minute.

For development, `python scripts/install_plugin.py` links `plugin/` into KiCad's plugin
folder instead, so code changes take effect without rebuilding. Don't install both: they
share an identifier.

Then click **Musubi: connect an AI agent** (the two-ring button) in the schematic or PCB
editor. Musubi starts an MCP server for the open project and shows the command that
connects Claude Code. It also copies that command to the clipboard. The address is the
same for every project, so you only need to run the command once:

```sh
claude mcp add --transport http --scope user musubi http://127.0.0.1:47263/mcp
```

The server always serves the project where you last clicked the button. Clicking it in
another project moves the server to that project. To use a different port, set
`MUSUBI_PORT` before you start KiCad.

### From Claude Code (or Claude Desktop) directly, over stdio

```sh
musubi init path/to/project
claude mcp add musubi -- musubi mcp path/to/project
```

### With the built-in agent

```sh
musubi chat path/to/project                     # Claude (ANTHROPIC_API_KEY or `ant auth login`)
musubi chat path/to/project --provider openai --model qwen3:8b   # a local model via Ollama
```

### By hand

```sh
musubi outline P            musubi generate P schematic     musubi place P
musubi submit P cmds.json   musubi generate P pcb           musubi route P --ground GND
musubi erc P / drc P        musubi autonomy P propose       musubi proposals / accept ID
```

## Layout

| path | what |
|------|------|
| `src/musubi/design/` | the design model, commands, session (autonomy, proposals, history), checks |
| `src/musubi/kicad/` | S-expressions, library search, schematic and board writers, placement, kicad-cli, pcbnew tasks and Freerouting, the IPC bridge |
| `src/musubi/pipeline.py` | generate, check, place, route, and export, step by step |
| `src/musubi/agent/` | the MCP server, the built-in agent and its model providers, skills (how-tos for agents) |
| `plugin/` | the KiCad IPC plugin (`plugin.json` and its actions) |
| `tests/` | pytest; the tests that need KiCad's libraries skip when KiCad isn't installed |

## Status

What works, checked against KiCad 10.0.3:

- Design capture, library search, and pin and footprint validation.
- A generated schematic for a small regulator circuit passes ERC with 0 errors.
- The generated board loads in pcbnew. DRC shows 0 errors and 0 schematic-parity
  issues; the only open items are the connections still to route.
- Automatic placement and autorouting with Freerouting 2.5, with a ground pour. The
  routed board passes DRC with 0 errors and 0 unconnected items. Routing works on a
  copy of the board, so a failed run leaves the board as it was.
- The MCP server over stdio and HTTP, the built-in agent loop, and the KiCad plugin's
  launch path.

Not done yet:

- No back-side placement.
- One schematic sheet only, with no hierarchy.
- Net classes and design rules are written to `.kicad_pro` only, not as custom DRC
  rules.
- Placement is a greedy start, not an optimiser.
- The plugin shows a dialog only. There's no chat panel inside KiCad yet.
