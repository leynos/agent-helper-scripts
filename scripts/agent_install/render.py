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

import yaml

from .manifest import Agent

_BARE_TOML_KEY = re.compile(r"[A-Za-z0-9_-]+")
# Characters that ``json.dumps`` leaves raw: YAML rejects the controls and
# noncharacters and folds the line separators, and TOML rejects DEL.
_YAML_UNSAFE = re.compile("[\x7f-\x9f\u2028\u2029\ufffe\uffff]")
_TOML_UNSAFE = re.compile("\x7f")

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


def _quoted(text: str, unsafe: re.Pattern[str]) -> str:
    """Quote a string as the playbook does, escaping what JSON leaves raw.

    The result differs from the playbook's only for characters that would make
    its file invalid or change the value.
    """
    quoted = json.dumps(text, ensure_ascii=False)
    return unsafe.sub(lambda match: f"\\u{ord(match[0]):04x}", quoted)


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
            return _quoted(str(value), _YAML_UNSAFE)


def _yaml_key(key: object) -> str:
    """Write a string key bare where YAML reads it back, else quoted."""
    if not isinstance(key, str):
        return str(key)
    if not _YAML_UNSAFE.search(key):
        try:
            if yaml.safe_load(f"{key}: 0") == {key: 0}:
                return key
        except (yaml.YAMLError, ValueError):  # ValueError: impossible date
            pass
    return _quoted(key, _YAML_UNSAFE)


def _yaml_dump(mapping: cabc.Mapping[str, object], indent: int = 0) -> str:
    """Render a block-style YAML mapping."""
    lines: list[str] = []
    pad = " " * indent
    for raw, value in mapping.items():
        key = _yaml_key(raw)
        match value:
            case dict() if not value:
                lines.append(f"{pad}{key}: {{}}")
            case dict():
                lines.extend((f"{pad}{key}:", _yaml_dump(value, indent + 2)))
            case list() if not value:
                lines.append(f"{pad}{key}: []")
            case list():
                lines.extend((f"{pad}{key}:", _yaml_items(value, indent + 2)))
            case _:
                lines.append(f"{pad}{key}: {_yaml_scalar(value)}")
    return "\n".join(lines)


def _yaml_items(items: cabc.Sequence[object], indent: int) -> str:
    """Render the items of a non-empty block-style YAML list."""
    lines: list[str] = []
    pad = " " * indent
    for item in items:
        match item:
            case dict() if not item:
                lines.append(f"{pad}- {{}}")
            case list() if not item:
                lines.append(f"{pad}- []")
            case dict():
                lines.extend((f"{pad}-", _yaml_dump(item, indent + 2)))
            case list():
                lines.extend((f"{pad}-", _yaml_items(item, indent + 2)))
            case _:
                lines.append(f"{pad}- {_yaml_scalar(item)}")
    return "\n".join(lines)


def _markdown(frontmatter: cabc.Mapping[str, object], body: str) -> str:
    """Join front matter and a body with normalized line endings."""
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


def claude(agent: Agent, _home: Path) -> str:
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


def droid(agent: Agent, _home: Path) -> str:
    """Render ``~/.factory/droids/<slug>.md`` from the neutral fields."""
    managed = {"name": agent.name, "description": agent.description}
    return _markdown(_ordered(managed, {}), agent.instructions)


def agy(agent: Agent, _home: Path) -> str:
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
    return key if _BARE_TOML_KEY.fullmatch(key) else _quoted(key, _TOML_UNSAFE)


def _toml_value(value: object) -> str:
    """Render a TOML scalar, inline array or inline table."""
    match value:
        case dict():
            pairs = ", ".join(_toml_pairs(value.items()))
            return f"{{ {pairs} }}" if pairs else "{}"
        case bool():
            return "true" if value else "false"
        case int():
            return str(value)
        case float():
            return repr(value)
        case str():
            return _quoted(value, _TOML_UNSAFE)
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


def _toml_pairs(mapping: cabc.Iterable[tuple[str, object]]) -> list[str]:
    """Render ``key = value`` lines."""
    return [f"{_toml_key(key)} = {_toml_value(value)}" for key, value in mapping]


def _toml_path(path: cabc.Sequence[str]) -> str:
    """Render a dotted table name."""
    return ".".join(map(_toml_key, path))


def _separated(blocks: cabc.Sequence[list[str]]) -> list[str]:
    """Join blocks of lines with a blank line between each."""
    lines: list[str] = []
    for block in blocks:
        lines.extend(["", *block] if lines else block)
    return lines


def _toml_array(path: list[str], rows: cabc.Sequence[dict[str, object]]) -> list[str]:
    """Render an array of tables."""
    header = f"[[{_toml_path(path)}]]"
    return _separated([[header, *_toml_pairs(row.items())] for row in rows])


def _toml_kind(value: object) -> str:
    """Classify a value by where the writer puts it."""
    if isinstance(value, dict):
        return "table"
    return "array" if _is_table_array(value) else "scalar"


def _toml_table(prefix: list[str], mapping: cabc.Mapping[str, object]) -> list[str]:
    """Render one table: scalars, then sub-tables, then arrays of tables."""
    grouped: dict[str, list[tuple[str, object]]] = {
        "scalar": [],
        "table": [],
        "array": [],
    }
    for key, value in mapping.items():
        grouped[_toml_kind(value)].append((key, value))
    sections = [
        *(_toml_table([*prefix, key], value) for key, value in grouped["table"]),  # type: ignore[arg-type]
        *(_toml_array([*prefix, key], value) for key, value in grouped["array"]),  # type: ignore[arg-type]
    ]
    header = [f"[{_toml_path(prefix)}]"] if prefix else []
    body = _toml_pairs(grouped["scalar"])
    if body and sections:
        body.append("")
    return [*header, *body, *_separated(sections)]


def dump_toml(document: cabc.Mapping[str, object]) -> str:
    """Render a mapping as the playbook's TOML writer does."""
    lines = _toml_table([], document)
    return "\n".join(lines).rstrip() + "\n"


def _expand_home(value: str, home: Path) -> str:
    """Expand a leading ``~/`` to the home being installed into."""
    return str(home / value.removeprefix("~/")) if value.startswith("~/") else value


def _codex_mcp_servers(
    names: cabc.Sequence[str] | None, home: Path
) -> dict[str, object] | None:
    """Return Codex's map of selected server definitions."""
    if names is None:
        return None
    servers: dict[str, object] = {}
    for name in names:
        definition = _CODEX_MCP_SERVERS[name]
        env = {
            key: _expand_home(value, home)
            for key, value in definition["env"].items()  # type: ignore[attr-defined]
        }
        servers[name] = {"command": definition["command"], "env": env}
    return servers


def codex(agent: Agent, home: Path) -> str:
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
        "mcp_servers": _codex_mcp_servers(block.get("mcp_servers"), home),  # type: ignore[arg-type]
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
