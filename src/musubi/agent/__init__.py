"""Agents: the MCP server that outside agents use, and the built-in agent."""

from __future__ import annotations

import os

DEFAULT_PORT = 47263  # one address for every project, so an MCP client registers it once


def server_port() -> int:
    """The localhost port of the HTTP MCP server: MUSUBI_PORT, else DEFAULT_PORT."""
    try:
        return int(os.environ.get("MUSUBI_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT
