"""Load and validate ``agents/subagents.yml``.

The checks mirror those of the playbook's modules, so a manifest the playbook
would refuse is refused here too, before anything is written. Where the
playbook would coerce a value of the wrong type, this loader rejects it.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from pathlib import Path
import re

import yaml

AGENTS_KEY = "agent_tools_subagents"
SCRIPTS_KEY = "agent_tools_subagent_scripts"

_CLAUDE_IDENTIFIER = re.compile(r"^[a-z]+(-[a-z]+)*$")
_FILE_SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9_-])?")
_SCRIPT_NAME = re.compile(r"[a-z][a-z0-9-]*")
_CLAUDE_MANAGED_KEYS = ("name", "description", "model", "tools")
_CODEX_MCP_SERVERS = ("context_pack",)
_AGY_KEYS = frozenset({"enabled", "model"})
_AGY_MODELS = ("inherit", "flash", "pro")
_STATES = ("present", "absent")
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
_MERGE_TAG = "tag:yaml.org,2002:merge"
# PyYAML reads a bare ``=`` key as the string.
_VALUE_TAG = "tag:yaml.org,2002:value"
# Ansible's ``bool`` filter treats these as true and everything else as false.
_TRUE_WORDS = frozenset({"y", "yes", "on", "1", "true", "t", "1.0"})


class ManifestError(ValueError):
    """Report a manifest that must not be installed."""


@dataclasses.dataclass(frozen=True, slots=True)
class Agent:
    """One validated subagent entry.

    ``providers`` holds only the providers that are enabled for this entry.
    Droid has no provider flag, so it is never listed there.
    """

    name: str
    slug: str | None
    state: str
    description: str
    instructions: str
    providers: cabc.Mapping[str, cabc.Mapping[str, object]]


@dataclasses.dataclass(frozen=True, slots=True)
class Script:
    """One validated entry of the scripts list."""

    name: str
    kind: str
    state: str


@dataclasses.dataclass(frozen=True, slots=True)
class Manifest:
    """The validated agents and scripts of one manifest."""

    agents: tuple[Agent, ...]
    scripts: tuple[Script, ...]


def slugify(name: str) -> str:
    """Return the playbook's file slug for ``name``."""
    text = re.sub(r"[^a-z0-9._-]+", "-", name.strip().lower())
    text = re.sub(r"-{2,}", "-", text)
    return text.strip("-._") or "resource"


def file_slug(agent: Agent) -> str:
    """Return the file stem of an agent's definition."""
    return agent.slug or slugify(agent.name)


def _require(condition: object, message: str) -> None:
    """Raise :class:`ManifestError` with ``message`` unless ``condition``."""
    if not condition:
        raise ManifestError(message)


def _mapping(value: object, subject: str) -> dict[str, object]:
    """Return ``value`` as a mapping, treating an absent value as empty."""
    if value is None:
        return {}
    _require(isinstance(value, dict), f"{subject} must be a mapping")
    return dict(value)  # type: ignore[call-overload]


def _string(value: object, subject: str) -> str:
    """Return ``value`` if it is a string."""
    _require(isinstance(value, str), f"{subject} must be a string")
    return value  # type: ignore[return-value]


def _optional_string(block: cabc.Mapping[str, object], key: str, subject: str) -> None:
    """Reject a managed optional string that is not one, or is blank."""
    if (value := block.get(key)) is not None:
        text = _string(value, f"{subject}.{key}")
        _require(text.strip(), f"{subject}.{key} must not be empty when provided")


def _optional_strings(block: cabc.Mapping[str, object], key: str, subject: str) -> None:
    """Reject a managed optional list that is not a list of strings."""
    value = block.get(key)
    _require(
        value is None
        or (isinstance(value, list) and all(isinstance(item, str) for item in value)),
        f"{subject}.{key} must be a list of strings",
    )


def _enabled(block: cabc.Mapping[str, object], *, default: bool) -> bool:
    """Apply Ansible's ``default(...) | bool`` to a provider's ``enabled``."""
    value = block.get("enabled", default)
    return str(value).lower() in _TRUE_WORDS


def _check_user_scope(block: cabc.Mapping[str, object], subject: str) -> None:
    """Reject a scope the playbook cannot deploy either.

    The role passes no ``project_dir``, so its modules fail on any scope
    other than ``user``.
    """
    scope = block.get("scope", "user")
    _require(scope in (None, "user"), f"{subject}.scope must be 'user', got {scope!r}")


def _check_mcp_server_name(name: object, subject: str) -> None:
    """Reject an empty, padded or non-string MCP server name."""
    text = _string(name, subject)
    _require(text.strip(), f"{subject} must not be empty")
    _require(text == text.strip(), f"{subject} must not have surrounding whitespace")


def _check_claude_mcp_servers(servers: object, subject: str) -> None:
    """Check the ``mcpServers`` shape that tool grants are derived from."""
    _require(isinstance(servers, list), f"{subject} must be a list")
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
    extra = _mapping(block.get("extra_frontmatter"), f"{subject}.extra_frontmatter")
    if overlap := sorted(key for key in _CLAUDE_MANAGED_KEYS if key in extra):
        msg = (
            f"{subject}.extra_frontmatter must not override managed keys: "
            f"{', '.join(overlap)}"
        )
        raise ManifestError(msg)
    if block.get("tools") is not None and "mcpServers" in extra:
        _check_claude_mcp_servers(
            extra["mcpServers"], f"{subject}.extra_frontmatter.mcpServers"
        )


def _check_claude(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> None:
    """Apply the checks of ``claude_code_subagent``."""
    for field, value in (("name", agent.name), ("slug", agent.slug)):
        _require(
            value is None or _CLAUDE_IDENTIFIER.fullmatch(value),
            f"{subject}: {field} must use lowercase letters and hyphens only, "
            f"got {value!r}",
        )
    _check_user_scope(block, subject)
    if agent.state != "present":
        return
    _require(agent.description.strip(), f"{subject}: description is required")
    _optional_string(block, "model", subject)
    _optional_strings(block, "tools", subject)
    _check_claude_extra(block, subject)


def _check_codex(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> None:
    """Apply the checks of ``codex_cli_subagent``."""
    slug = file_slug(agent)
    # The module does not check this; a separator would leave the directory.
    _require(
        "/" not in slug and slug not in (".", ".."),
        f"{subject}: slug must be a file name, got {slug!r}",
    )
    _require(
        slug not in _CODEX_SETTINGS,
        f"{subject}: {slug!r} is a Codex setting in [agents]; choose another slug",
    )
    _check_user_scope(block, subject)
    if agent.state != "present":
        return
    _require(agent.description, f"{subject}: description is required")
    _require(agent.instructions, f"{subject}: instructions are required")
    for key in ("model", "reasoning_effort", "sandbox_mode"):
        _optional_string(block, key, subject)
    _optional_strings(block, "nickname_candidates", subject)
    _optional_strings(block, "mcp_servers", subject)
    _mapping(block.get("extra"), f"{subject}.extra")
    for server in block.get("mcp_servers") or []:  # type: ignore[attr-defined]
        _require(
            server in _CODEX_MCP_SERVERS,
            f"{subject}: unsupported Codex subagent MCP server {server!r}; "
            f"supported names: {', '.join(_CODEX_MCP_SERVERS)}",
        )


def _check_agy(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> None:
    """Check the ``agy`` provider block."""
    if unknown := sorted(set(block) - _AGY_KEYS):
        msg = f"{subject} has unknown fields: {', '.join(unknown)}"
        raise ManifestError(msg)
    model = block.get("model")
    _require(
        model is None or model in _AGY_MODELS,
        f"{subject}.model must be one of {', '.join(_AGY_MODELS)}, got {model!r}",
    )
    _require(
        _FILE_SLUG.fullmatch(file_slug(agent)),
        f"{subject}: slug must be a file name, got {file_slug(agent)!r}",
    )
    if agent.state == "present":
        _require(agent.description.strip(), f"{subject}: description is required")


def _check_droid(agent: Agent, subject: str) -> None:
    """Apply the checks of ``factory_droid_droid``."""
    _require(
        _FILE_SLUG.fullmatch(file_slug(agent)),
        f"{subject}: slug must start with a letter or number, use only letters, "
        "numbers, dots, underscores or hyphens, and not end with a dot",
    )
    if agent.state == "present":
        _require(agent.instructions.strip(), f"{subject}: instructions are required")


_PROVIDER_CHECKS = {"claude": _check_claude, "codex": _check_codex, "agy": _check_agy}


def _parse_agent(raw: object, index: int) -> Agent:
    """Validate one entry of the subagent list."""
    subject = f"{AGENTS_KEY}[{index}]"
    entry = _mapping(raw, subject)
    name = _string(entry.get("name"), f"{subject}.name")
    _require(name, f"{subject}.name is required")
    subject = f"subagent {name!r}"
    slug = entry.get("slug")
    state = entry.get("state", "present")
    _require(state in _STATES, f"{subject}: state must be present or absent")
    blocks = _mapping(entry.get("providers"), f"{subject}.providers")
    providers = {}
    for provider in _PROVIDER_CHECKS:
        block = _mapping(blocks.get(provider), f"{subject}.providers.{provider}")
        if _enabled(block, default=provider == "agy"):
            providers[provider] = block
    agent = Agent(
        name=name,
        slug=None if slug is None else _string(slug, f"{subject}.slug"),
        state=str(state),
        description=_string(entry.get("description"), f"{subject}.description"),
        instructions=_string(entry.get("instructions"), f"{subject}.instructions"),
        providers=providers,
    )
    _check_droid(agent, subject)
    for provider, block in providers.items():
        _PROVIDER_CHECKS[provider](agent, block, f"{subject}.providers.{provider}")
    return agent


def _parse_script(raw: object, index: int) -> Script:
    """Validate one entry of the scripts list."""
    subject = f"{SCRIPTS_KEY}[{index}]"
    entry = _mapping(raw, subject)
    if unknown := sorted(str(key) for key in set(entry) - {"name", "kind", "state"}):
        msg = f"{subject} has unknown fields: {', '.join(unknown)}"
        raise ManifestError(msg)
    name = _string(entry.get("name"), f"{subject}.name")
    _require(
        _SCRIPT_NAME.fullmatch(name),
        f"{subject}.name must match ^[a-z][a-z0-9-]*$, got {name!r}",
    )
    kind = entry.get("kind", "executable")
    _require(
        kind in ("executable", "library"),
        f"script {name!r}: kind must be executable or library, got {kind!r}",
    )
    state = entry.get("state", "present")
    _require(state in _STATES, f"script {name!r}: state must be present or absent")
    return Script(name=name, kind=str(kind), state=str(state))


def _require_unique(values: cabc.Iterable[str], subject: str) -> None:
    """Reject a repeated value."""
    seen: set[str] = set()
    for value in values:
        _require(value not in seen, f"duplicate {subject}: {value}")
        seen.add(value)


def parse_manifest(document: object) -> Manifest:
    """Validate a parsed manifest document.

    Parameters
    ----------
    document : object
        The value loaded from the manifest's YAML.

    Returns
    -------
    Manifest
        The validated agents and scripts.

    Raises
    ------
    ManifestError
        If any entry is invalid. A missing or empty scripts list is valid.
    """
    root = _mapping(document, "the manifest")
    raw_agents = root.get(AGENTS_KEY)
    _require(isinstance(raw_agents, list), f"{AGENTS_KEY} must be a list")
    raw_scripts = root.get(SCRIPTS_KEY, [])
    _require(isinstance(raw_scripts, list), f"{SCRIPTS_KEY} must be a list")
    agents = tuple(_parse_agent(raw, i) for i, raw in enumerate(raw_agents))  # type: ignore[arg-type]
    scripts = tuple(_parse_script(raw, i) for i, raw in enumerate(raw_scripts))  # type: ignore[arg-type]
    _require_unique((agent.name for agent in agents), "subagent name")
    _require_unique((file_slug(agent) for agent in agents), "subagent slug")
    _require_unique((script.name for script in scripts), "script name")
    return Manifest(agents=agents, scripts=scripts)


class _UniqueKeyLoader(yaml.SafeLoader):
    """Refuse a mapping whose written keys would collapse into one.

    Keys are compared as constructed, so ``yes`` and ``true``, or ``1`` and
    ``0x1``, collide as they would in the dictionary. The check precedes the
    expansion of merge keys, so overriding a merged value stays ordinary YAML.
    """

    def __init__(self, stream: str) -> None:
        """Track the mappings whose keys have been checked."""
        super().__init__(stream)
        self._checked: set[yaml.MappingNode] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        """Check the keys written in ``node``, then expand its merge keys.

        Every constructed or merged mapping passes through here, and only the
        first visit sees it before merged pairs are added to it.
        """
        if node not in self._checked:
            self._checked.add(node)
            self._require_distinct_keys(node)
        super().flatten_mapping(node)

    def _require_distinct_keys(self, node: yaml.MappingNode) -> None:
        """Compare the constructed values of the keys written in ``node``."""
        seen: set[object] = set()
        for key_node, _ in node.value:
            # A collection as a key is refused later, as unhashable.
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag == _MERGE_TAG:
                continue
            key = (
                key_node.value
                if key_node.tag == _VALUE_TAG
                else self.construct_object(key_node, deep=True)
            )
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"repeated key {key_node.value!r}", key_node.start_mark
                )
            seen.add(key)


# PyYAML reports syntax as YAMLError, but lets these out of its constructors for
# a scalar it cannot convert, such as an impossible date or ``!!bool x``.
_LOAD_ERRORS = (OSError, yaml.YAMLError, ValueError, LookupError, AttributeError)


def load_manifest(path: Path) -> Manifest:
    """Read and validate the manifest at ``path``.

    Raises
    ------
    ManifestError
        If the file cannot be read or parsed, or its content is invalid.
    """
    try:
        # A SafeLoader subclass: it constructs no arbitrary objects.
        document = yaml.load(  # noqa: S506
            path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader
        )
    except _LOAD_ERRORS as error:
        msg = f"cannot read the manifest {path}: {error}"
        raise ManifestError(msg) from error
    return parse_manifest(document)
