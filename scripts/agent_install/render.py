"""Render each CLI's subagent file.

The YAML and TOML writers reproduce the playbook's deterministic writers byte
for byte, so an installer run on a playbook-managed host changes nothing.
"""

from __future__ import annotations

import collections.abc as cabc
import datetime as dt
import json
from pathlib import Path
import re

from .manifest import Agent

_BARE_TOML_KEY = re.compile(r"[A-Za-z0-9_-]+")

# The server definitions ``codex_cli_subagent`` knows. Codex starts servers
# without a shell, so a leading "~" is expanded when the file is written.
_CODEX_MCP_SERVERS: dict[str, dict[str, object]] = {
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


def _yaml_scalar(value: object) -> str:
    """Render one front matter scalar."""
    match value:
        case bool():
            return "true" if value else "false"
        case None:
            return "null"
        case int() | float():
            return str(value)
        case _:
            return json.dumps(str(value), ensure_ascii=False)


def _yaml_dump(mapping: cabc.Mapping[str, object], indent: int = 0) -> str:
    """Render a block-style YAML mapping."""
    lines: list[str] = []
    pad = " " * indent
    for key, value in mapping.items():
        match value:
            case dict() if not value:
                lines.append(f"{pad}{key}: {{}}")
            case dict():
                lines.extend((f"{pad}{key}:", _yaml_dump(value, indent + 2)))
            case list() if not value:
                lines.append(f"{pad}{key}: []")
            case list():
                lines.append(f"{pad}{key}:")
                for item in value:
                    if isinstance(item, dict):
                        lines.extend((f"{pad}  -", _yaml_dump(item, indent + 4)))
                    else:
                        lines.append(f"{pad}  - {_yaml_scalar(item)}")
            case _:
                lines.append(f"{pad}{key}: {_yaml_scalar(value)}")
    return "\n".join(lines)


def _markdown(frontmatter: cabc.Mapping[str, object], body: str) -> str:
    """Join front matter and a body with normalised line endings."""
    text = body.replace("\r\n", "\n").replace("\r", "\n").rstrip()
    document = f"---\n{_yaml_dump(frontmatter)}\n---\n"
    return f"{document}\n{text}\n" if text else document


def _ordered(
    managed: cabc.Mapping[str, object], extra: cabc.Mapping[str, object]
) -> dict[str, object]:
    """Order managed keys first, then sorted extras, dropping unset values."""
    merged = {**managed, **extra}
    keys = dict.fromkeys([*managed, *sorted(merged)])
    return {key: merged[key] for key in keys if merged[key] is not None}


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


def claude(agent: Agent) -> str:
    """Render ``~/.claude/agents/<slug>.md``."""
    block = agent.providers["claude"]
    extra = block.get("extra_frontmatter") or {}
    managed = {
        "name": agent.name,
        "description": agent.description,
        "model": block.get("model"),
        "tools": _claude_tools(block.get("tools"), extra),  # type: ignore[arg-type]
    }
    return _markdown(_ordered(managed, extra), agent.instructions)  # type: ignore[arg-type]


def droid(agent: Agent) -> str:
    """Render ``~/.factory/droids/<slug>.md`` from the neutral fields."""
    managed = {"name": agent.name, "description": agent.description}
    return _markdown(_ordered(managed, {}), agent.instructions)


def agy(agent: Agent) -> str:
    """Render ``~/.gemini/config/agents/<slug>.md``.

    ``tools`` is never written: agy's documentation warns that an unknown tool
    name can hang the subagent, so the other CLIs' names must not reach it.
    """
    managed = {
        "name": agent.name,
        "description": agent.description,
        "model": agent.providers["agy"].get("model"),
        "mainAgent": False,
        "subagent": True,
    }
    front = {key: value for key, value in managed.items() if value is not None}
    return _markdown(front, agent.instructions)


def _toml_key(key: str) -> str:
    """Quote a TOML key unless it can stand bare."""
    return key if _BARE_TOML_KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _toml_value(value: object) -> str:
    """Render a TOML scalar or inline array."""
    match value:
        case bool():
            return "true" if value else "false"
        case int():
            return str(value)
        case float():
            return repr(value)
        case str():
            return json.dumps(value, ensure_ascii=False)
        case dt.date() | dt.time():
            return value.isoformat()
        case list():
            return "[" + ", ".join(_toml_value(item) for item in value) + "]"
        case _:
            msg = f"unsupported TOML value type: {type(value).__name__}"
            raise TypeError(msg)


def _is_table_array(value: object) -> bool:
    """Return whether ``value`` renders as an array of tables."""
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, dict) for item in value)
    )


def _toml_table(
    lines: list[str], prefix: list[str], mapping: cabc.Mapping[str, object]
) -> None:
    """Append one table: scalars, then sub-tables, then arrays of tables."""
    scalars, tables, arrays = [], [], []
    for key, value in mapping.items():
        if isinstance(value, dict):
            tables.append((key, value))
        elif _is_table_array(value):
            arrays.append((key, value))
        else:
            scalars.append((key, value))
    if prefix:
        lines.append(f"[{'.'.join(map(_toml_key, prefix))}]")
    lines.extend(f"{_toml_key(key)} = {_toml_value(value)}" for key, value in scalars)
    if scalars and (tables or arrays):
        lines.append("")
    for index, (key, value) in enumerate(tables):
        _toml_table(lines, [*prefix, key], value)
        if index != len(tables) - 1 or arrays:
            lines.append("")
    for index, (key, rows) in enumerate(arrays):
        header = ".".join(map(_toml_key, [*prefix, key]))
        for position, row in enumerate(rows):  # type: ignore[arg-type]
            lines.append(f"[[{header}]]")
            lines.extend(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in row.items())
            if position != len(rows) - 1:  # type: ignore[arg-type]
                lines.append("")
        if index != len(arrays) - 1:
            lines.append("")


def dump_toml(document: cabc.Mapping[str, object]) -> str:
    """Render a mapping as the playbook's TOML writer does."""
    lines: list[str] = []
    _toml_table(lines, [], document)
    return "\n".join(lines).rstrip() + "\n"


def _codex_mcp_servers(names: cabc.Sequence[str] | None) -> dict[str, object] | None:
    """Return Codex's map of selected server definitions."""
    if names is None:
        return None
    servers: dict[str, object] = {}
    for name in names:
        definition = _CODEX_MCP_SERVERS[name]
        env = {
            key: str(Path(value).expanduser()) if value.startswith("~") else value
            for key, value in definition["env"].items()  # type: ignore[attr-defined]
        }
        servers[name] = {"command": definition["command"], "env": env}
    return servers


def codex(agent: Agent) -> str:
    """Render ``~/.codex/agents/<slug>.toml``."""
    block = agent.providers["codex"]
    desired = {
        "name": agent.name,
        "description": agent.description,
        "developer_instructions": agent.instructions,
        "nickname_candidates": block.get("nickname_candidates"),
        "model": block.get("model"),
        "model_reasoning_effort": block.get("reasoning_effort"),
        "sandbox_mode": block.get("sandbox_mode"),
        "mcp_servers": _codex_mcp_servers(block.get("mcp_servers")),  # type: ignore[arg-type]
    }
    for key, value in (block.get("extra") or {}).items():  # type: ignore[attr-defined]
        desired.setdefault(key, value)
    return dump_toml({k: v for k, v in desired.items() if v is not None})


def codex_registry_entry(agent: Agent, config_file: str) -> dict[str, object]:
    """Build the ``[agents.<slug>]`` table of Codex's ``config.toml``."""
    entry = {
        "description": agent.description,
        "config_file": config_file,
        "nickname_candidates": agent.providers["codex"].get("nickname_candidates"),
    }
    return {key: value for key, value in entry.items() if value is not None}
