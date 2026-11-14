import pytest
from conftest import needs_kicad

from musubi.design.session import USER, Actor, Session, init_project
from musubi.errors import MusubiError

AGENT = Actor("agent", "test")
pytestmark = needs_kicad


def _design(tmp_path):
    init_project(tmp_path, "t")
    s = Session(tmp_path)
    s.submit([{"op": "add_component", "symbol": "Device:R", "value": "1k",
               "footprint": "Resistor_SMD:R_0603_1608Metric"},
              {"op": "add_component", "symbol": "Device:LED",
               "footprint": "LED_SMD:LED_0805_2012Metric"}], USER)  # fmt: skip
    return s


def test_refs_pins_by_name_and_all_or_none(tmp_path):
    s = _design(tmp_path)
    assert [c.ref for c in s.design.components] == ["R1", "D1"]
    s.submit([{"op": "connect", "net": "A", "pins": ["R1.2", "D1.A"]}], USER)
    assert s.design.net("A").pins == ["R1.2", "D1.2"]
    with pytest.raises(MusubiError) as err:  # the second command fails: nothing is kept
        s.submit([{"op": "connect", "net": "K", "pins": ["D1.K"]},
                  {"op": "connect", "net": "B", "pins": ["R1.2"]}], USER)  # fmt: skip
    assert err.value.code == "conflict"
    assert err.value.details["command_index"] == 1
    assert s.design.net("K") is None


def test_bad_pin_and_footprint_mismatch(tmp_path):
    s = _design(tmp_path)
    with pytest.raises(MusubiError) as err:
        s.submit([{"op": "connect", "net": "X", "pins": ["R1.9"]}], USER)
    assert err.value.code == "bad_pin"
    with pytest.raises(MusubiError) as err:
        s.submit([{"op": "add_component", "symbol": "Regulator_Linear:LM7805_TO220",
                   "footprint": "Resistor_SMD:R_0603_1608Metric"}], USER)  # fmt: skip
    assert err.value.code == "footprint_mismatch"


def test_autonomy_levels(tmp_path):
    s = _design(tmp_path)
    d = s.design
    d.agent.autonomy = "advise"
    s.store.save(d)
    with pytest.raises(MusubiError) as err:
        s.submit([{"op": "add_note", "text": "x"}], AGENT)
    assert err.value.code == "not_allowed"
    d.agent.autonomy = "propose"
    s.store.save(d)
    out = s.submit([{"op": "add_note", "text": "use 0805"}], AGENT, "hand soldering")
    assert out["status"] == "proposed" and s.design.notes == []
    with pytest.raises(MusubiError):
        s.accept(out["proposal"], AGENT)  # only the user accepts
    s.accept(out["proposal"])
    assert s.design.notes == ["use 0805"] and s.proposals() == []


def test_rename_moves_connections(tmp_path):
    s = _design(tmp_path)
    s.submit([{"op": "connect", "net": "A", "pins": ["R1.2", "D1.2"]},
              {"op": "place", "ref": "R1", "x": 5, "y": 5},
              {"op": "update_component", "ref": "R1", "new_ref": "R10"}], USER)  # fmt: skip
    d = s.design
    assert d.net("A").pins == ["R10.2", "D1.2"] and "R10" in d.placements
