"""The agent window: each connector against a scripted agent, and the server's routes."""

import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from musubi.design.session import init_project
from musubi.window.acp import AcpAgent
from musubi.window.builtin import Builtin
from musubi.window.catalog import AgentSpec, Settings, agents
from musubi.window.claude_code import ClaudeCode
from musubi.window.events import musubi_kind

REPO = Path(__file__).resolve().parent.parent
FAKES = Path(__file__).resolve().parent / "fakes"
MCP = "http://127.0.0.1:1/mcp"
sys.path.insert(0, str(REPO / "plugin"))
import _common


class Recorder:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.cond = threading.Condition()

    def __call__(self, event: dict) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def wait(self, pred, timeout: float = 30) -> dict:
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                found = next((e for e in self.events if pred(e)), None)
                if found:
                    return found
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError(f"timed out; events: {self.events}")
                self.cond.wait(left)

    def of(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["type"] == kind]

    def text(self) -> str:
        return "".join(e["text"] for e in self.of("text"))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "board"
    root.mkdir()
    init_project(root, "board")
    return root


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "settings.json")


def test_claude_code_turn_with_permission(project, settings):
    spec = AgentSpec("claude-code", "Claude Code", "claude-code",
                     [sys.executable, str(FAKES / "fake_claude.py")])
    rec = Recorder()
    c = ClaudeCode(spec, project, MCP, settings, rec)
    try:
        c.start()
        model = rec.of("options")[-1]["options"][0]
        assert [ch["value"] for ch in model["choices"]] == ["default", "haiku"]
        c.prompt("hello")
        ask = rec.wait(lambda e: e["type"] == "permission")
        assert ask["title"].startswith("Bash") and [o["id"] for o in ask["options"]] == [
            "allow_once", "_always", "reject_once", "_all"]
        assert ask["options"][1]["label"] == "Always allow Bash"
        c.answer(ask["id"], "allow_once")
        rec.wait(lambda e: e["type"] == "turn_end")
        assert rec.text() == f"You said: hello (tools at {MCP}) Done."
        tool = [e for e in rec.of("tool") if e["id"] == "tu1"]
        assert tool[0]["kind"] == "execute" and tool[-1]["status"] == "done"
        assert tool[-1]["output"] == [{"type": "terminal", "text": "hi"}]
        assert rec.of("plan")[-1]["items"] == [{"content": "Say hi", "status": "active"}]
        assert not [e for e in rec.of("tool") if e["id"] == "tu2"]  # the plan isn't a card
        assert rec.of("status")[-1]["state"] == "ready"

        c.set_option("model", "haiku")
        assert settings.pref("claude-code", "model") == "haiku"
        assert rec.of("options")[-1]["options"][0]["current"] == "haiku"
    finally:
        c.close()


def test_claude_code_rejected_tool_fails(project, settings):
    spec = AgentSpec("claude-code", "Claude Code", "claude-code",
                     [sys.executable, str(FAKES / "fake_claude.py")])
    rec = Recorder()
    c = ClaudeCode(spec, project, MCP, settings, rec)
    try:
        c.start()
        c.prompt("hello")
        c.answer(rec.wait(lambda e: e["type"] == "permission")["id"], "reject_once")
        rec.wait(lambda e: e["type"] == "turn_end")
        assert [e for e in rec.of("tool") if e["id"] == "tu1"][-1]["status"] == "failed"
    finally:
        c.close()


def test_claude_code_always_allow_a_tool_for_the_conversation(project, settings):
    spec = AgentSpec("claude-code", "Claude Code", "claude-code",
                     [sys.executable, str(FAKES / "fake_claude.py")])
    rec = Recorder()
    c = ClaudeCode(spec, project, MCP, settings, rec)
    try:
        c.start()
        c.prompt("one")
        c.answer(rec.wait(lambda e: e["type"] == "permission")["id"], "_always")
        rec.wait(lambda e: e["type"] == "turn_end")
        assert c.approvals.allowed == {"Bash"}
        c.prompt("two")  # Bash again: no prompt this time
        rec.wait(lambda e: e["type"] == "turn_end" and len(rec.of("turn_end")) == 2)
        assert len(rec.of("permission")) == 1
        assert any(e.get("approved") == "auto" for e in rec.of("tool") if e["id"] == "tu1")
        assert [e for e in rec.of("tool") if e["id"] == "tu1"][-1]["status"] == "done"
    finally:
        c.close()


def test_acp_allow_all_in_this_conversation(project, settings):
    spec = AgentSpec("fake", "Fake", "acp", [sys.executable, str(FAKES / "fake_acp.py")])
    rec = Recorder()
    c = AcpAgent(spec, project, MCP, settings, rec)
    try:
        c.start()
        c.prompt("one")
        ask = rec.wait(lambda e: e["type"] == "permission")
        assert [o["label"] for o in ask["options"]] == [
            "Allow", "Always allow edits", "Reject", "Allow all in this conversation"]
        c.answer(ask["id"], "_all")
        rec.wait(lambda e: e["type"] == "turn_end")
        assert c.approvals.mode == "conversation"
        assert [e for e in rec.of("tool") if e["id"] == "c1"][-1]["status"] == "done"
        c.prompt("two")
        rec.wait(lambda e: e["type"] == "turn_end" and len(rec.of("turn_end")) == 2)
        assert len(rec.of("permission")) == 1
        assert "approvals" not in settings.data or settings.data["approvals"] == "ask"
    finally:
        c.close()


def test_approvals_levels_and_open_prompts(settings):
    from musubi.window.approvals import Approvals
    from musubi.window.base import ALLOW_ONCE, REJECT, Connector

    changes = []
    approvals = Approvals(settings, lambda: changes.append(approvals.event()))
    c = Connector(AgentSpec("x", "X", "acp"), Path("."), MCP, settings, Recorder())
    c.approvals = approvals
    answer = []
    t = threading.Thread(target=lambda: answer.append(c.ask("run it", [ALLOW_ONCE, REJECT],
                                                            key="execute")))  # fmt: skip
    t.start()
    for _ in range(100):
        if c._asks:
            break
        time.sleep(0.01)
    approvals.set_mode("conversation")
    c.reconsider()  # the hub does this on every change
    t.join(5)
    assert answer == ["allow_once"]
    approvals.new_conversation()
    assert approvals.mode == "ask" and not approvals.allowed
    approvals.set_mode("always")
    assert Settings(settings.path).data["approvals"] == "always"  # saved
    assert Approvals(Settings(settings.path)).mode == "always"
    approvals.new_conversation()
    assert approvals.mode == "always"  # "always" outlasts a conversation
    assert changes[-1]["mode"] == "always"


def test_acp_agent_turn_with_permission(project, settings):
    spec = AgentSpec("fake", "Fake", "acp", [sys.executable, str(FAKES / "fake_acp.py")])
    rec = Recorder()
    c = AcpAgent(spec, project, MCP, settings, rec)
    try:
        c.start()
        mode = rec.of("options")[-1]["options"][0]
        assert mode["category"] == "mode" and mode["current"] == "ask"
        c.prompt("hi")
        ask = rec.wait(lambda e: e["type"] == "permission")
        c.answer(ask["id"], "yes")
        assert rec.wait(lambda e: e["type"] == "turn_end")["reason"] == "end_turn"
        assert rec.text() == f"echo: hi via {MCP}"
        tool = [e for e in rec.of("tool") if e["id"] == "c1"]
        assert tool[0]["output"][0] == {"type": "diff", "path": "a.txt", "old": None, "new": "x"}
        assert tool[-1]["status"] == "done"
        assert rec.of("usage")[-1]["used"] == 1234
        assert rec.of("plan")[-1]["items"][0]["status"] == "done"

        c.set_option(mode["id"], "code")
        rec.wait(lambda e: e["type"] == "options" and e["options"][0]["current"] == "code")
        assert settings.pref("fake", "mode") == "code"
    finally:
        c.close()


class FakeOpenAI(BaseHTTPRequestHandler):
    """/v1/models, and /v1/chat/completions that calls `outline` once, then answers."""

    calls = 0

    def log_message(self, *args) -> None:
        pass

    def _json(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._json({"data": [{"id": "tiny"}]})

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        FakeOpenAI.calls += 1
        if FakeOpenAI.calls == 1:
            message = {"role": "assistant", "content": "Looking.", "tool_calls": [{
                "id": "call1", "type": "function",
                "function": {"name": "outline", "arguments": "{}"}}]}
        else:
            message = {"role": "assistant", "content": "The design is empty."}
        self._json({"choices": [{"message": message}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3}})


def test_builtin_agent_with_a_local_model(project, settings):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1"
    settings.local_servers = [url]
    settings.set_pref("musubi", "model", f"local:{url}|tiny")
    rec = Recorder()
    c = Builtin(AgentSpec("musubi", "Musubi agent", "builtin"), project, MCP, settings, rec)
    try:
        c.start()
        model = rec.of("options")[-1]["options"][0]
        assert model["current"] == f"local:{url}|tiny"
        assert any(ch["group"] == url.split("//")[1].removesuffix("/v1")
                   for ch in model["choices"])  # fmt: skip
        c.prompt("what is there?")
        rec.wait(lambda e: e["type"] == "turn_end")
        assert rec.text() == "Looking.The design is empty."
        tool = [e for e in rec.of("tool")]
        assert tool[0]["title"] == "outline" and tool[0]["kind"] == "read"
        assert tool[-1]["status"] == "done"
        assert rec.of("usage")[-1]["totals"]["input"] == 14
    finally:
        c.close()
        server.shutdown()


def test_catalog_lists_agents_and_custom_ones(settings):
    settings.data["agents"] = [{"id": "mine", "name": "Mine", "command": sys.executable,
                                "args": ["x"]},
                               {"id": "gone", "command": "no-such-program-here"}]  # fmt: skip
    found = {a.id: a for a in agents(settings)}
    assert {"claude-code", "musubi", "codex", "gemini", "mine", "gone"} <= set(found)
    assert found["musubi"].available
    assert found["mine"].available and found["mine"].command == [sys.executable, "x"]
    assert not found["gone"].available


def test_musubi_tool_kinds():
    assert musubi_kind("search_symbols") == "search"
    assert musubi_kind("mcp__musubi__outline") == "read"
    assert musubi_kind("run_drc") == "execute"
    assert musubi_kind("connect") == "edit"


def _get(url: str, host: str | None = None):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    return urllib.request.urlopen(req, timeout=10)


def test_server_routes_and_event_stream(project, tmp_path):
    settings = tmp_path / "server-settings.json"
    settings.write_text(json.dumps({"default_agent": "fake", "agents": [
        {"id": "fake", "name": "Fake", "command": sys.executable,
         "args": [str(FAKES / "fake_acp.py")]}]}), encoding="utf-8")
    with socket_port() as port:
        pass
    env = _common.environment(REPO / "src")
    env.update(MUSUBI_PORT=str(port), MUSUBI_SETTINGS=str(settings))
    proc = subprocess.Popen([sys.executable, "-m", "musubi", "serve", str(project)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        for _ in range(120):
            info = _common.server_info(project, port)
            if info:
                break
            time.sleep(0.25)
        else:
            raise AssertionError("the server did not come up")
        ui = info["ui"]
        token = ui.split("?t=")[1]
        base = f"http://127.0.0.1:{port}"
        assert b"<title>Musubi</title>" in _get(ui).read()
        for bad in (f"{base}/ui/api/info", f"{base}/ui/api/info?t=wrong"):
            with pytest.raises(urllib.error.HTTPError) as err:
                _get(bad)
            assert err.value.code == 403
        with pytest.raises(urllib.error.HTTPError):  # a DNS-rebinding page's Host header
            _get(f"{base}/ui/api/info?t={token}", host="evil.example:80")

        stream = _get(f"{base}/ui/api/events?t={token}")
        seen: list[dict] = []

        def until(pred) -> dict:
            for raw in stream:
                line = raw.decode().strip()
                if line.startswith("data: "):
                    seen.append(json.loads(line[6:]))
                    if pred(seen[-1]):
                        return seen[-1]
            raise AssertionError(f"the stream ended; saw {seen}")

        until(lambda e: e["type"] == "status" and e["state"] == "ready")
        assert json.loads(_get(f"{base}/ui/api/info?t={token}").read())["agent"]["id"] == "fake"

        def post(path: str, body: dict) -> dict:
            req = urllib.request.Request(f"{base}{path}?t={token}", data=json.dumps(body).encode(),
                                         method="POST")  # fmt: skip
            return json.loads(urllib.request.urlopen(req, timeout=10).read())

        assert post("/ui/api/prompt", {"text": "hello"}) == {"ok": True}
        ask = until(lambda e: e["type"] == "permission")
        post("/ui/api/permission", {"id": ask["id"], "option": "yes"})
        until(lambda e: e["type"] == "turn_end")
        assert any(e["type"] == "user" and e["text"] == "hello" for e in seen)
        reply = "".join(e["text"] for e in seen if e["type"] == "text")
        assert reply == f"echo: hello via {base}/mcp"  # the agent got musubi's MCP server
        stream.close()
    finally:
        proc.kill()
        proc.wait(timeout=10)


class socket_port:
    def __enter__(self) -> int:
        import socket

        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        return self.sock.getsockname()[1]

    def __exit__(self, *exc) -> None:
        self.sock.close()
