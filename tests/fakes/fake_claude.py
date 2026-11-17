"""A stand-in for the claude CLI's stream-json mode: one scripted turn with a Bash call
that needs permission. It reports the MCP server it was given in its first reply."""

import json
import sys

args = sys.argv[1:]
mcp = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["musubi"]["url"]
model = args[args.index("--model") + 1] if "--model" in args else "default"


def out(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def ok(request_id: str, response: dict | None = None) -> None:
    out({"type": "control_response", "response": {"subtype": "success", "request_id": request_id,
                                                  "response": response or {}}})


def delta(text: str) -> None:
    out({"type": "stream_event", "parent_tool_use_id": None,
         "event": {"type": "content_block_delta", "index": 0,
                   "delta": {"type": "text_delta", "text": text}}})


for line in sys.stdin:
    m = json.loads(line)
    if m["type"] == "control_request":
        sub = m["request"]["subtype"]
        if sub == "initialize":
            ok(m["request_id"], {"models": [{"value": "default", "displayName": "Default"},
                                            {"value": "haiku", "displayName": "Haiku"}],
                                 "current_permission_mode": "default"})
            out({"type": "system", "subtype": "init", "model": f"fake-{model}"})
        else:
            ok(m["request_id"])
    elif m["type"] == "user":
        delta(f"You said: {m['message']['content']} (tools at {mcp})")
        out({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
            {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "echo hi"}},
            {"type": "tool_use", "id": "tu2", "name": "TodoWrite", "input": {"todos": [
                {"content": "Say hi", "status": "in_progress"}]}}]}})
        out({"type": "control_request", "request_id": "cli-1", "request": {
            "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "echo hi"},
            "tool_use_id": "tu1",
            "permission_suggestions": [{"type": "addRules"}]}})
    elif m["type"] == "control_response":  # the answer to can_use_tool
        allowed = m["response"]["response"].get("behavior") == "allow"
        out({"type": "user", "parent_tool_use_id": None, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "tu1", "is_error": not allowed,
             "content": "hi" if allowed else "denied"}]}})
        delta(" Done.")
        out({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
             "stop_reason": "end_turn", "total_cost_usd": 0.25,
             "usage": {"input_tokens": 10, "output_tokens": 5},
             "modelUsage": {"fake": {"contextWindow": 200000}}})
