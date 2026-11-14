import json

from musubi.kicad import ipc


class FakeKiCad:
    def get_version(self):
        return "10.0.3 (10.0.3)"


def test_project_found_from_kiprjmod(tmp_path, monkeypatch):
    (tmp_path / "board.kicad_sch").write_text("")
    monkeypatch.setenv("KIPRJMOD", str(tmp_path))
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "none"))
    assert ipc._project_for(FakeKiCad(), "board.kicad_sch") == tmp_path


def test_project_found_from_recent_projects(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "board.kicad_sch").write_text("")
    config = tmp_path / "config" / "10.0"
    config.mkdir(parents=True)
    other = str(tmp_path / "other" / "x.kicad_pro")
    history = [other, str(project / "board.kicad_pro")]
    (config / "kicad.json").write_text(json.dumps({"system": {"file_history": history}}))
    monkeypatch.delenv("KIPRJMOD", raising=False)
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "config"))
    assert ipc._project_for(FakeKiCad(), "board.kicad_sch") == project
    assert ipc._project_for(FakeKiCad(), "missing.kicad_sch") is None
