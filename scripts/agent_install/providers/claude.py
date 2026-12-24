"""Claude Code: the rules, settings and file of its provider block.

The checks are those of the playbook's ``claude_code_subagent`` module.
``manifest.py`` calls :func:`parse` and ``install.py`` calls :func:`render`,
which writes ``~/.claude/agents/<slug>.md`` through ``render.py``.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from pathlib import Path
import re

from .. import render as writers
from ..model import (
    Agent,
    ManifestError,
    check_user_scope,
    mapping,
    optional_string,
    optional_strings,
    require,
    string,
)

_IDENTIFIER = re.compile(r"^[a-z]+(-[a-z]+)*$")
_MANAGED_KEYS = ("name", "description", "model", "tools")


@dataclasses.dataclass(frozen=True, slots=True)
class Settings:
    """What a Claude agent file takes beyond the neutral fields."""

    model: str | None = None
    tools: tuple[str, ...] | None = None
    extra_frontmatter: cabc.Mapping[str, object] = dataclasses.field(
        default_factory=dict
    )


def _check_mcp_server_name(name: object, subject: str) -> None:
    """Reject an empty, padded or non-string MCP server name."""
    text = string(name, subject)
    require(text.strip(), f"{subject} must not be empty")
    require(text == text.strip(), f"{subject} must not have surrounding whitespace")


def _check_claude_mcp_servers(servers: object, subject: str) -> None:
    """Check the ``mcpServers`` shape that tool grants are derived from."""
    require(isinstance(servers, list), f"{subject} must be a list")
    for index, server in enumerate(servers):  # type: ignore[arg-type]
        field = f"{subject}[{index}]"
        match server:
            case str():
                _check_mcp_server_name(server, field)
            case dict() if server:
                for name in server:
                    _check_mcp_server_name(name, f"{field} server names")
            case _:
                msg = f"{field} must be a server name or a non-empty mapping"
                raise ManifestError(msg)


def _check_claude_extra(block: cabc.Mapping[str, object], subject: str) -> None:
    """Check ``extra_frontmatter`` against the managed keys and tool grants."""
    extra = mapping(block.get("extra_frontmatter"), f"{subject}.extra_frontmatter")
    if overlap := sorted(key for key in _MANAGED_KEYS if key in extra):
        msg = (
            f"{subject}.extra_frontmatter must not override managed keys: "
            f"{', '.join(overlap)}"
        )
        raise ManifestError(msg)
    if block.get("tools") is not None and "mcpServers" in extra:
        _check_claude_mcp_servers(
            extra["mcpServers"], f"{subject}.extra_frontmatter.mcpServers"
        )


def parse(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> Settings:
    """Check the block of an agent and return its settings.

    An absent agent's optional fields are neither checked nor kept.
    """
    for field, value in (("name", agent.name), ("slug", agent.slug)):
        require(
            value is None or _IDENTIFIER.fullmatch(value),
            f"{subject}: {field} must use lowercase letters and hyphens only, "
            f"got {value!r}",
        )
    check_user_scope(block, subject)
    if agent.state != "present":
        return Settings()
    require(agent.description.strip(), f"{subject}: description is required")
    optional_string(block, "model", subject)
    optional_strings(block, "tools", subject)
    _check_claude_extra(block, subject)
    tools = block.get("tools")
    return Settings(
        model=block.get("model"),  # type: ignore[arg-type]
        tools=None if tools is None else tuple(tools),  # type: ignore[arg-type]
        extra_frontmatter=block.get("extra_frontmatter") or {},  # type: ignore[arg-type]
    )


def _claude_tools(
    tools: cabc.Sequence[str] | None, extra: cabc.Mapping[str, object]
) -> list[str] | None:
    """Append a wildcard grant for each MCP server to an explicit tool list."""
    if tools is None:
        return None
    granted = list(tools)
    for server in extra.get("mcpServers") or []:  # type: ignore[attr-defined]
        for name in [server] if isinstance(server, str) else server:
            if (wildcard := f"mcp__{name}__*") not in granted:
                granted.append(wildcard)
    return granted


def render(agent: Agent, _home: Path) -> str:
    """Render ``~/.claude/agents/<slug>.md``."""
    settings: Settings = agent.providers["claude"]  # type: ignore[assignment]
    managed = {
        "name": agent.name,
        "description": agent.description,
        "model": settings.model,
        "tools": _claude_tools(settings.tools, settings.extra_frontmatter),
    }
    front = writers.ordered(managed, settings.extra_frontmatter)
    return writers.markdown(front, agent.instructions)
