import asyncio
import re

import pytest
from conftest import needs_kicad

from musubi.agent.agent import Agent
from musubi.agent.mcp import build_server
from musubi.agent.providers import Reply, ScriptedProvider, ToolCall
from musubi.agent.skills import skills
from musubi.design.session import Session, init_project


def test_skills_name_real_tools(tmp_path):
    init_project(tmp_path, "t")
    names = {t.name for t in asyncio.run(build_server(tmp_path).list_tools())}
    for s in skills().values():
        for word in re.findall(r"`([a-z_]+)\(", s.body):  # tools are written as `name(...)`
            assert word in names, f"skill {s.name} names unknown tool {word}"


@needs_kicad
def test_agent_builds_through_tools(tmp_path):
    init_project(tmp_path, "t")
    provider = ScriptedProvider([
        Reply(tool_calls=[ToolCall("1", "set_goals", {"goals": ["Blink an LED"]}),
                          ToolCall("2", "add_component", {"symbol": "Device:LED",
                                   "footprint": "LED_SMD:LED_0805_2012Metric"})]),
        Reply(tool_calls=[ToolCall("3", "connect", {"net": "X", "pins": ["D1.9"]})]),
        Reply(text="Added D1."),
    ])  # fmt: skip
    agent = Agent(tmp_path, provider)
    assert agent.ask("make a blinker") == "Added D1."
    d = Session(tmp_path).design
    assert d.goals == ["Blink an LED"] and d.components[0].ref == "D1"
    results = [x for kind, x in provider.seen if kind == "tools"]
    _, text, is_error = results[1][0]
    assert is_error and "bad_pin" in text  # the error reached the model
    assert Session(tmp_path).store.history()[-1]["actor"]["name"] == "built-in"


def test_mcp_off_refuses_outside_agents(tmp_path):
    init_project(tmp_path, "t")
    s = Session(tmp_path)
    d = s.design
    d.agent.mcp = "off"
    s.store.save(d)
    with pytest.raises(Exception, match="not_allowed"):
        asyncio.run(build_server(tmp_path).call_tool("outline", {}))
