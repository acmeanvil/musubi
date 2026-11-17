"""A stand-in Agent Client Protocol agent: one scripted turn with an edit that needs
permission. It reports the MCP server it was given in its reply."""

import json
import sys

servers: list = []
prompt_id = None


def send(message: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def update(u: dict) -> None:
    send({"method": "session/update", "params": {"sessionId": "s1", "update": u}})


for line in sys.stdin:
    m = json.loads(line)
    method = m.get("method")
    if method == "initialize":
        send({"id": m["id"], "result": {"protocolVersion": 1, "authMethods": [],
                                        "agentCapabilities": {"mcpCapabilities": {"http": True}}}})
    elif method == "session/new":
        servers = m["params"]["mcpServers"]
        send({"id": m["id"], "result": {"sessionId": "s1", "modes": {
            "currentModeId": "ask",
            "availableModes": [{"id": "ask", "name": "Ask"}, {"id": "code", "name": "Code"}]}}})
    elif method == "session/set_mode":
        send({"id": m["id"], "result": {}})
        update({"sessionUpdate": "current_mode_update", "currentModeId": m["params"]["modeId"]})
    elif method == "session/prompt":
        prompt_id = m["id"]
        text = m["params"]["prompt"][0]["text"]
        update({"sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"echo: {text} via {servers[0]['url']}"}})
        update({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "Write a.txt",
                "kind": "edit", "status": "pending",
                "content": [{"type": "diff", "path": "a.txt", "oldText": None, "newText": "x"}]})
        send({"id": 900, "method": "session/request_permission", "params": {
            "sessionId": "s1", "toolCall": {"toolCallId": "c1"},
            "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}})
    elif m.get("id") == 900:  # the permission answer
        outcome = m["result"]["outcome"]
        update({"sessionUpdate": "tool_call_update", "toolCallId": "c1",
                "status": "completed" if outcome.get("optionId") == "yes" else "failed"})
        update({"sessionUpdate": "plan", "entries": [
            {"content": "Write a.txt", "priority": "high", "status": "completed"}]})
        update({"sessionUpdate": "usage_update", "used": 1234, "size": 100000})
        send({"id": prompt_id, "result": {"stopReason": "end_turn"}})
    elif "id" in m and method:
        send({"id": m["id"], "error": {"code": -32601, "message": "not here"}})
