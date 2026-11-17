"""The agents the window offers, and the choices it remembers.

Settings live in settings.json in musubi's config folder (%APPDATA%\\musubi on Windows,
~/.config/musubi elsewhere; MUSUBI_SETTINGS names another file). The app writes it:

    {"default_agent": "claude-code",
     "prefs": {"claude-code": {"model": "opus", "mode": "default"}},
     "local_servers": ["http://localhost:11434/v1", "http://localhost:1234/v1"],
     "agents": [{"id": "my-agent", "name": "My agent", "command": "my-agent",
                 "args": ["--acp"], "env": {"KEY": "value"}}]}

"agents" adds any Agent Client Protocol agent by its command.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

LOCAL_SERVERS = ["http://localhost:11434/v1", "http://localhost:1234/v1"]  # Ollama, LM Studio
KEYRING_SERVICE = "musubi"


@dataclass
class AgentSpec:
    id: str
    name: str
    kind: str  # "claude-code", "builtin" or "acp"
    command: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    note: str = ""  # what it is, shown under its name
    missing: str = ""  # why it can't start here, if it can't

    @property
    def available(self) -> bool:
        return not self.missing

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "note": self.note, "missing": self.missing}


def find_claude() -> str | None:
    """The Claude Code CLI. Its Windows installer doesn't always put it on PATH."""
    found = shutil.which("claude")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / ("claude.exe" if sys.platform == "win32"
                                                  else "claude")  # fmt: skip
    return str(candidate) if candidate.is_file() else None


# ACP agents started through npx (each needs Node.js).
_NPX_AGENTS = [
    ("codex", "Codex", ["@agentclientprotocol/codex-acp"], "OpenAI's coding agent, via ACP"),
    ("gemini", "Gemini CLI", ["@google/gemini-cli", "--acp"], "Google's agent, via ACP"),
    ("qwen-code", "Qwen Code", ["@qwen-code/qwen-code", "--acp"], "Qwen's agent, via ACP"),
]


def agents(settings: Settings) -> list[AgentSpec]:
    claude = find_claude()
    found = [
        AgentSpec("claude-code", "Claude Code", "claude-code", [claude] if claude else [],
                  note="your Claude Code login and settings",
                  missing="" if claude else "install Claude Code: claude.com/claude-code"),
        AgentSpec("musubi", "Musubi agent", "builtin",
                  note="the Claude API, or a local model (Ollama, LM Studio)"),
    ]  # fmt: skip
    npx = shutil.which("npx")
    for id_, name, args, note in _NPX_AGENTS:
        found.append(AgentSpec(id_, name, "acp", [npx, "-y", *args] if npx else [], note=note,
                               missing="" if npx else "needs Node.js (nodejs.org)"))  # fmt: skip
    for entry in settings.data.get("agents", []):
        try:
            command = [entry["command"], *entry.get("args", [])]
            spec = AgentSpec(str(entry["id"]), str(entry.get("name", entry["id"])), "acp",
                             command, {str(k): str(v) for k, v in entry.get("env", {}).items()},
                             note=str(entry.get("note", "an ACP agent from settings.json")))  # fmt: skip
        except (KeyError, TypeError, AttributeError):
            continue
        if not shutil.which(command[0]) and not Path(command[0]).is_file():
            spec.missing = f"{command[0]} was not found"
        found = [a for a in found if a.id != spec.id] + [spec]
    return found


def find(settings: Settings, agent_id: str) -> AgentSpec | None:
    return next((a for a in agents(settings) if a.id == agent_id), None)


def settings_path() -> Path:
    if os.environ.get("MUSUBI_SETTINGS"):
        return Path(os.environ["MUSUBI_SETTINGS"])
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "musubi" / "settings.json"
    return Path.home() / ".config" / "musubi" / "settings.json"


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings_path()
        self._lock = threading.Lock()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    @property
    def default_agent(self) -> str:
        return str(self.data.get("default_agent", ""))

    @default_agent.setter
    def default_agent(self, agent_id: str) -> None:
        self.data["default_agent"] = agent_id
        self.save()

    def pref(self, agent_id: str, key: str) -> str | None:
        value = self.data.get("prefs", {}).get(agent_id, {}).get(key)
        return str(value) if value else None

    def set_pref(self, agent_id: str, key: str, value: str) -> None:
        self.data.setdefault("prefs", {}).setdefault(agent_id, {})[key] = value
        self.save()

    @property
    def local_servers(self) -> list[str]:
        servers = self.data.get("local_servers")
        return [str(s) for s in servers] if isinstance(servers, list) else list(LOCAL_SERVERS)

    @local_servers.setter
    def local_servers(self, urls: list[str]) -> None:
        self.data["local_servers"] = urls
        self.save()


def secret(name: str) -> str | None:
    """An API key: the environment first, then the OS credential store."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, name)
    except Exception:  # noqa: BLE001 - no keyring package or no backend: no stored key
        return None


def store_secret(name: str, value: str) -> None:
    import keyring

    if value:
        keyring.set_password(KEYRING_SERVICE, name, value)
    else:
        try:
            keyring.delete_password(KEYRING_SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass


def default_agent(settings: Settings) -> AgentSpec:
    """The saved default when it can run here, else the first agent that can."""
    offered = agents(settings)
    chosen = next((a for a in offered if a.id == settings.default_agent and a.available), None)
    return chosen or next(a for a in offered if a.available)  # the built-in one always is
