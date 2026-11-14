import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _builder():
    spec = importlib.util.spec_from_file_location("build_package", REPO / "scripts" / "build_package.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_package_is_installable(tmp_path):
    pytest.importorskip("jsonschema")
    zip_path = _builder().build(tmp_path)  # validates metadata.json against KiCad's schema
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        meta = json.loads(z.read("metadata.json"))
        plugin = json.loads(z.read("plugins/plugin.json"))
    assert {"plugins/plugin.json", "plugins/requirements.txt", "resources/icon.png",
            "plugins/lib/musubi/__init__.py", "plugins/lib/musubi/kicad/pcbnew_tasks.py",
            "plugins/lib/musubi/agent/skills/routing.md"} <= names  # fmt: skip
    assert not any("__pycache__" in n for n in names)
    assert meta["identifier"] == plugin["identifier"]
    assert meta["versions"][0]["runtime"] == "ipc"
    for action in plugin["actions"]:  # every icon the actions name is in the package
        for icon in action.get("icons-light", []) + action.get("icons-dark", []):
            assert f"plugins/{icon}" in names
