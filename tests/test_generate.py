import json

import pytest
from conftest import needs_cli, needs_kicad

from musubi import pipeline
from musubi.design.session import USER, Session, init_project
from musubi.errors import MusubiError
from musubi.kicad import board_tools, schematic
from musubi.kicad.sexpr import child, children, parse

pytestmark = needs_kicad


def _has_router() -> bool:
    try:
        board_tools._freerouting()
    except MusubiError:
        return False
    return True


needs_router = pytest.mark.skipif(not _has_router(), reason="Freerouting not installed")

PSU = [
    {"op": "add_component", "symbol": "Connector:Conn_01x02_Pin", "ref": "J1",
     "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
    {"op": "add_component", "symbol": "Regulator_Linear:LM7805_TO220", "ref": "U1"},
    {"op": "add_component", "symbol": "Device:C", "value": "330n",
     "footprint": "Capacitor_SMD:C_0805_2012Metric"},
    {"op": "add_component", "symbol": "Device:C", "value": "100n",
     "footprint": "Capacitor_SMD:C_0805_2012Metric"},
    {"op": "connect", "net": "VIN", "pins": ["J1.1", "U1.VI", "C1.1"]},
    {"op": "connect", "net": "GND", "pins": ["J1.2", "U1.GND", "C1.2", "C2.2"]},
    {"op": "connect", "net": "+5V", "pins": ["U1.VO", "C2.1"]},
    {"op": "set_board", "width_mm": 40, "height_mm": 30},
]  # fmt: skip


@pytest.fixture
def psu(tmp_path):
    init_project(tmp_path, "psu")
    Session(tmp_path).submit(PSU, USER)
    return tmp_path


def test_schematic_labels_every_connected_pin(psu):
    root = parse(schematic.build(Session(psu).design))
    labels = [x[1] for x in children(root, "label")]
    assert sorted(set(labels)) == ["+5V", "GND", "VIN"]
    assert labels.count("GND") == 5  # four pins and the net's PWR_FLAG
    flags = [s for s in children(root, "symbol") if child(s, "lib_id")[1] == "power:PWR_FLAG"]
    assert len(flags) == 2  # VIN and GND reach power inputs only through passive pins


@needs_cli
def test_erc_and_drc_clean_before_routing(psu):
    out = pipeline.generate_schematic(psu)
    assert out["erc"]["errors"] == 0, out["erc"]
    pipeline.auto_place(psu, USER)
    pipeline.generate_pcb(psu)
    drc = pipeline.run_drc(psu)
    assert drc["errors"] == 0 and drc["parity_issues"] == 0, json.dumps(drc)[:2000]
    assert drc["unconnected"] > 0  # not routed yet


@needs_cli
@needs_router
def test_autoroute_with_ground_pour_is_drc_clean(psu):
    pipeline.generate_schematic(psu)
    pipeline.auto_place(psu, USER)
    pipeline.generate_pcb(psu)
    out = pipeline.autoroute(psu, ground_pour="GND")
    assert out["route"]["tracks"] > 0
    drc = out["drc"]
    assert drc["errors"] == 0 and drc["unconnected"] == 0, json.dumps(drc)[:2000]
    pipeline.autoroute(psu)  # the board musubi wrote is still musubi's, so it may route again


def test_failed_route_leaves_the_board_alone(psu, monkeypatch):
    pipeline.generate_pcb(psu, normalize=False)
    board = psu / "psu.kicad_pcb"
    before = board.read_bytes()

    def fail(*a, **k):
        raise MusubiError("no router", code="router_unavailable")

    monkeypatch.setattr(board_tools, "autoroute", fail)
    monkeypatch.setattr(board_tools, "pcbnew_task", lambda *a, **k: {})
    with pytest.raises(MusubiError, match="no router"):
        pipeline.autoroute(psu, ground_pour="GND")
    assert board.read_bytes() == before
    Session(psu).store.check_writable(board, overwrite=False)  # still musubi's, not locked


def test_edited_files_are_not_overwritten(psu):
    pipeline.generate_schematic(psu)
    sch = psu / "psu.kicad_sch"
    sch.write_text(sch.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(MusubiError) as err:
        pipeline.generate_schematic(psu)
    assert err.value.code == "modified_outside"
    pipeline.generate_schematic(psu, overwrite=True)
    assert list((psu / "musubi" / "backups").iterdir())


def test_placements_stay_on_board_and_sync_back(psu):
    pipeline.auto_place(psu, USER)
    d = Session(psu).design
    assert set(d.placements) == {"J1", "U1", "C1", "C2"}
    for p in d.placements.values():
        assert 0 <= p.x <= 40 and 0 <= p.y <= 30
    pipeline.generate_pcb(psu, normalize=False)
    Session(psu).submit([{"op": "place", "ref": "C1", "x": 1, "y": 1}], USER)
    out = pipeline.sync_from_pcb(psu, USER)  # the board file still has C1's old spot
    assert any("C1" in c for c in out["changes"])
