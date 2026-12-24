"""Validate a parsed ``agents/subagents.yml`` document.

The checks mirror those of the playbook's modules, so a manifest the playbook
would refuse is refused here too, before anything is written. Where the
playbook would coerce a value of the wrong type, this module rejects it.
``manifest_yaml.py`` reads the file, ``providers/`` holds each CLI's own rules,
and ``model.py`` the values returned.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import re

from .model import (
    Agent,
    Manifest,
    ManifestError,
    Script,
    file_slug,
    mapping,
    require,
    slugify,
    string,
)
from .providers import agy, claude, codex, droid

__all__ = [
    "AGENTS_KEY",
    "RESERVED_SCRIPT_NAMES",
    "SCRIPTS_KEY",
    "Agent",
    "Manifest",
    "ManifestError",
    "Script",
    "file_slug",
    "parse_manifest",
    "slugify",
]

AGENTS_KEY = "agent_tools_subagents"
SCRIPTS_KEY = "agent_tools_subagent_scripts"

_SCRIPT_NAME = re.compile(r"[a-z][a-z0-9-]*")
_STATES = ("present", "absent")
#: Executables that the playbook puts in ``~/.local/bin`` or runs by path. A
#: script may neither replace one nor, when retired, remove it. The parity gate
#: compares this with the role's own lists.
RESERVED_SCRIPT_NAMES = frozenset(
    {
        "claude",
        "codegraph-mcp",
        "codex",
        "droid",
        "get-pr",
        "get-project",
        "markdownlint",
        "mcp-context-pack",
        "mdformat-all",
        "notdeadyet",
        "playwright-mcp-podman",
    }
)
# Ansible's ``bool`` filter treats these as true and everything else as false.
_TRUE_WORDS = frozenset({"y", "yes", "on", "1", "true", "t", "1.0"})


_PROVIDERS = {"claude": claude.parse, "codex": codex.parse, "agy": agy.parse}


def _enabled(block: cabc.Mapping[str, object], *, default: bool) -> bool:
    """Apply Ansible's ``default(...) | bool`` to a provider's ``enabled``."""
    value = block.get("enabled", default)
    return str(value).lower() in _TRUE_WORDS


def _parse_agent(raw: object, index: int) -> Agent:
    """Validate one entry of the subagent list."""
    subject = f"{AGENTS_KEY}[{index}]"
    entry = mapping(raw, subject)
    name = string(entry.get("name"), f"{subject}.name")
    require(name, f"{subject}.name is required")
    subject = f"subagent {name!r}"
    slug = entry.get("slug")
    state = entry.get("state", "present")
    require(state in _STATES, f"{subject}: state must be present or absent")
    blocks = mapping(entry.get("providers"), f"{subject}.providers")
    enabled = {}
    for provider in _PROVIDERS:
        block = mapping(blocks.get(provider), f"{subject}.providers.{provider}")
        if _enabled(block, default=provider == "agy"):
            enabled[provider] = block
    agent = Agent(
        name=name,
        slug=None if slug is None else string(slug, f"{subject}.slug"),
        state=str(state),
        description=string(entry.get("description"), f"{subject}.description"),
        instructions=string(entry.get("instructions"), f"{subject}.instructions"),
        providers={},
    )
    droid.check(agent, subject)
    settings = {
        provider: _PROVIDERS[provider](agent, block, f"{subject}.providers.{provider}")
        for provider, block in enabled.items()
    }
    return dataclasses.replace(agent, providers=settings)


def _parse_script(raw: object, index: int) -> Script:
    """Validate one entry of the scripts list."""
    subject = f"{SCRIPTS_KEY}[{index}]"
    entry = mapping(raw, subject)
    if unknown := sorted(str(key) for key in set(entry) - {"name", "kind", "state"}):
        msg = f"{subject} has unknown fields: {', '.join(unknown)}"
        raise ManifestError(msg)
    name = string(entry.get("name"), f"{subject}.name")
    require(
        _SCRIPT_NAME.fullmatch(name),
        f"{subject}.name must match ^[a-z][a-z0-9-]*$, got {name!r}",
    )
    require(
        name not in RESERVED_SCRIPT_NAMES,
        f"script name {name!r} is reserved for an executable of the playbook",
    )
    kind = entry.get("kind", "executable")
    require(
        kind in ("executable", "library"),
        f"script {name!r}: kind must be executable or library, got {kind!r}",
    )
    state = entry.get("state", "present")
    require(state in _STATES, f"script {name!r}: state must be present or absent")
    return Script(name=name, kind=str(kind), state=str(state))


def _require_unique(values: cabc.Iterable[str], subject: str) -> None:
    """Reject a repeated value."""
    seen: set[str] = set()
    for value in values:
        require(value not in seen, f"duplicate {subject}: {value}")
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
    root = mapping(document, "the manifest")
    raw_agents = root.get(AGENTS_KEY)
    require(isinstance(raw_agents, list), f"{AGENTS_KEY} must be a list")
    raw_scripts = root.get(SCRIPTS_KEY, [])
    require(isinstance(raw_scripts, list), f"{SCRIPTS_KEY} must be a list")
    agents = tuple(_parse_agent(raw, i) for i, raw in enumerate(raw_agents))  # type: ignore[arg-type]
    scripts = tuple(_parse_script(raw, i) for i, raw in enumerate(raw_scripts))  # type: ignore[arg-type]
    _require_unique((agent.name for agent in agents), "subagent name")
    _require_unique((file_slug(agent) for agent in agents), "subagent slug")
    _require_unique((script.name for script in scripts), "script name")
    return Manifest(agents=agents, scripts=scripts)
