"""The agent window: one simple front end for any agent, after looking_glass's design.

    connectors  each speaks one agent's protocol and turns it into neutral events:
                claude_code.py  the Claude Code CLI (stream-json; no Node.js needed)
                acp.py          any Agent Client Protocol agent (Codex, Gemini CLI, ...)
                builtin.py      musubi's own agent: Claude API or a local model
    events.py   the neutral event vocabulary; the page only ever sees these
    hub.py      the conversation: the running connector, its event log, agent switching
    routes.py   HTTP routes on musubi's MCP server: the page, an event stream, actions
    catalog.py  the agents on offer and the saved choices (settings.json)
    app.py      a native window (wx + WebView2/WebKit) showing the page
    static/     the page itself: HTML, CSS and JavaScript in one file

Every agent gets musubi's MCP server, so whichever one is chosen works on the design
through the same tools, under the design's autonomy level.
"""
