"""Run pcbnew_tasks.py in KiCad's Python, and the Freerouting autorouter.

Routing goes board -> Specctra DSN -> Freerouting -> SES -> board. Freerouting needs
Java and its jar (MUSUBI_FREEROUTING_JAR or ~/.musubi/freerouting.jar, with java from
JAVA_HOME or PATH), or the Windows installer's freerouting.exe, which bundles Java.
https://github.com/freerouting/freerouting
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from musubi.errors import MusubiError
from musubi.kicad.paths import find_kicad

TASKS = Path(__file__).with_name("pcbnew_tasks.py")


def pcbnew_task(task: str, board: Path, *args: str, timeout: float = 600) -> dict:
    py = find_kicad().require_python()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    try:
        proc = subprocess.run([str(py), "-I", str(TASKS), task, str(board), *args],
                              capture_output=True, text=True, timeout=timeout, env=env,
                              encoding="utf-8", errors="replace")  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise MusubiError(f"pcbnew {task} timed out", code="timeout") from exc
    lines = [x for x in proc.stdout.splitlines() if x.startswith("{")]
    if not lines:
        raise MusubiError(f"pcbnew {task} failed: {(proc.stderr or proc.stdout).strip()[-600:]}",
                          code="kicad_failed")  # fmt: skip
    out = json.loads(lines[-1])
    if not out.get("ok"):
        raise MusubiError(f"pcbnew {task}: {out.get('error')}", code="kicad_failed")
    return out


def _freerouting() -> list[str]:
    """The command that runs Freerouting, without its arguments.

    Order: MUSUBI_FREEROUTING_JAR or ~/.musubi/freerouting.jar run with java (JAVA_HOME or
    PATH), then the Windows installer's freerouting.exe, which bundles its own Java.
    """
    jar = os.environ.get("MUSUBI_FREEROUTING_JAR") or str(Path.home() / ".musubi/freerouting.jar")
    java_home = os.environ.get("JAVA_HOME")
    java = str(Path(java_home) / "bin" / "java") if java_home else shutil.which("java")
    if java and Path(jar).is_file():
        return [java, "-jar", jar]
    if os.environ.get("LOCALAPPDATA") and not os.environ.get("MUSUBI_FREEROUTING_JAR"):
        exe = Path(os.environ["LOCALAPPDATA"]) / "freerouting" / "freerouting.exe"
        if exe.is_file():
            return [str(exe)]
    missing = []
    if not java:
        missing.append("Java (set JAVA_HOME or put java on PATH)")
    if not Path(jar).is_file():
        missing.append(f"freerouting.jar (set MUSUBI_FREEROUTING_JAR; looked at {jar})")
    raise MusubiError("autorouting needs " + " and ".join(missing) + ", or Freerouting's "
                      "Windows installer", code="router_unavailable",
                      details={"get": "https://github.com/freerouting/freerouting/releases"})


def autoroute(board: Path, work: Path, passes: int = 100, timeout: float = 1800) -> dict:
    command = _freerouting()
    dsn, ses = work / f"{board.stem}.dsn", work / f"{board.stem}.ses"
    ses.unlink(missing_ok=True)
    pcbnew_task("export_dsn", board, str(dsn))
    try:
        proc = subprocess.run([*command, "-de", str(dsn), "-do", str(ses),
                               "-mp", str(passes), "--gui.enabled=false",
                               # necking down at pads makes tracks thinner than the DRC minimum
                               "--router.automatic_neckdown=false"],
                              capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise MusubiError("Freerouting timed out", code="timeout") from exc
    if not ses.is_file():
        raise MusubiError(f"Freerouting wrote no session: {proc.stderr.strip()[-600:]}",
                          code="router_failed")  # fmt: skip
    out = pcbnew_task("import_ses", board, str(ses))
    return {"tracks": out.get("tracks"), "log_tail": proc.stdout.strip().splitlines()[-5:]}
