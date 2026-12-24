"""Codex CLI: the rules, settings and files of its provider block.

The checks are those of the playbook's ``codex_cli_subagent`` module.
``manifest.py`` calls :func:`parse`; ``install.py`` calls :func:`render` for
``~/.codex/agents/<slug>.toml`` and :func:`registry_entry` for the table that
``codex_config.py`` puts in ``config.toml``.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from pathlib import Path

from .. import render as writers
from ..model import (
    Agent,
    check_user_scope,
    file_slug,
    mapping,
    optional_string,
    optional_strings,
    require,
)

# Scalar settings Codex reads in ``[agents]``, current and earlier names. An
# agent registered under one would overwrite or delete the user's setting.
_CODEX_SETTINGS = frozenset(
    {
        "default_subagent_model",
        "default_subagent_reasoning_effort",
        "enabled",
        "interrupt_message",
        "job_max_runtime_seconds",
        "max_concurrent_threads_per_session",
        "max_depth",
        "max_threads",
    }
)
# The server definitions ``codex_cli_subagent`` knows. Codex starts servers
# without a shell, so a leading "~" is expanded when the file is written.
_MCP_SERVERS: dict[str, dict[str, object]] = {
    "context_pack": {
        "command": "mcp-context-pack",
        "env": {
            "CONTEXT_PACK_ROOT": "~/.local/state/context-pack",
            "CONTEXT_PACK_SOURCE_ROOT": "__SESSION_CWD__",
            "CONTEXT_PACK_LOG": "mcp_context_pack=info",
            "CONTEXT_PACK_INITIALIZE_TIMEOUT_MS": "20000",
            "CONTEXT_PACK_MAX_PACK_BYTES": "524288",
            "CONTEXT_PACK_MAX_SOURCE_BYTES": "2097152",
            "CONTEXT_PACK_EXPIRED_GRACE_SECONDS": "900",
        },
    },
}


@dataclasses.dataclass(frozen=True, slots=True)
class Settings:
    """What a Codex definition takes beyond the neutral fields."""

    nickname_candidates: tuple[str, ...] | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    sandbox_mode: str | None = None
    mcp_servers: tuple[str, ...] | None = None
    extra: cabc.Mapping[str, object] = dataclasses.field(default_factory=dict)


def _tuple(value: object) -> tuple[str, ...] | None:
    """Freeze an optional list."""
    return None if value is None else tuple(value)  # type: ignore[arg-type]


def parse(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> Settings:
    """Check the block of an agent and return its settings.

    An absent agent's optional fields are neither checked nor kept.
    """
    slug = file_slug(agent)
    # The module does not check this; a separator would leave the directory.
    require(
        "/" not in slug and slug not in (".", ".."),
        f"{subject}: slug must be a file name, got {slug!r}",
    )
    require(
        slug not in _CODEX_SETTINGS,
        f"{subject}: {slug!r} is a Codex setting in [agents]; choose another slug",
    )
    check_user_scope(block, subject)
    if agent.state != "present":
        return Settings()
    require(agent.description, f"{subject}: description is required")
    require(agent.instructions, f"{subject}: instructions are required")
    for key in ("model", "reasoning_effort", "sandbox_mode"):
        optional_string(block, key, subject)
    optional_strings(block, "nickname_candidates", subject)
    optional_strings(block, "mcp_servers", subject)
    mapping(block.get("extra"), f"{subject}.extra")
    for server in block.get("mcp_servers") or []:  # type: ignore[attr-defined]
        require(
            server in _MCP_SERVERS,
            f"{subject}: unsupported Codex subagent MCP server {server!r}; "
            f"supported names: {', '.join(_MCP_SERVERS)}",
        )
    return Settings(
        nickname_candidates=_tuple(block.get("nickname_candidates")),
        model=block.get("model"),  # type: ignore[arg-type]
        reasoning_effort=block.get("reasoning_effort"),  # type: ignore[arg-type]
        sandbox_mode=block.get("sandbox_mode"),  # type: ignore[arg-type]
        mcp_servers=_tuple(block.get("mcp_servers")),
        extra=block.get("extra") or {},  # type: ignore[arg-type]
    )


def _expand_home(value: str, home: Path) -> str:
    """Expand a leading ``~/`` to the home being installed into."""
    return str(home / value.removeprefix("~/")) if value.startswith("~/") else value


def _mcp_servers(
    names: cabc.Sequence[str] | None, home: Path
) -> dict[str, object] | None:
    """Return Codex's map of selected server definitions."""
    if names is None:
        return None
    servers: dict[str, object] = {}
    for name in names:
        definition = _MCP_SERVERS[name]
        env = {
            key: _expand_home(value, home)
            for key, value in definition["env"].items()  # type: ignore[attr-defined]
        }
        servers[name] = {"command": definition["command"], "env": env}
    return servers


def _nicknames(settings: Settings) -> list[str] | None:
    """Return the nickname candidates as the writers and ``config.toml`` take them."""
    names = settings.nickname_candidates
    return None if names is None else list(names)


def render(agent: Agent, home: Path) -> str:
    """Render ``~/.codex/agents/<slug>.toml``."""
    settings: Settings = agent.providers["codex"]  # type: ignore[assignment]
    desired = {
        "name": agent.name,
        "description": agent.description,
        "developer_instructions": agent.instructions,
        "nickname_candidates": _nicknames(settings),
        "model": settings.model,
        "model_reasoning_effort": settings.reasoning_effort,
        "sandbox_mode": settings.sandbox_mode,
        "mcp_servers": _mcp_servers(settings.mcp_servers, home),
    }
    for key, value in settings.extra.items():
        desired.setdefault(key, value)
    return writers.dump_toml({k: v for k, v in desired.items() if v is not None})


def registry_entry(agent: Agent, config_file: str) -> dict[str, object]:
    """Build the ``[agents.<slug>]`` table of Codex's ``config.toml``."""
    entry = {
        "description": agent.description,
        "config_file": config_file,
        "nickname_candidates": _nicknames(agent.providers["codex"]),  # type: ignore[arg-type]
    }
    return {key: value for key, value in entry.items() if value is not None}
