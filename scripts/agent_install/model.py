"""The validated manifest and the checks its parts share.

This is the vocabulary of the installer: ``manifest.py`` builds these values
from a parsed document, the modules in ``providers/`` add each CLI's rules and
settings, and ``install.py`` plans from them. It reads no file and knows no
serialization format.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import re

FILE_SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9_-])?")


class ManifestError(ValueError):
    """Report a manifest that must not be installed."""


@dataclasses.dataclass(frozen=True, slots=True)
class Agent:
    """One validated subagent entry.

    ``providers`` holds the settings of each provider enabled for this entry,
    as the value object of its module in ``providers/``. Droid has no provider
    flag, so it is never listed there.
    """

    name: str
    slug: str | None
    state: str
    description: str
    instructions: str
    providers: cabc.Mapping[str, object]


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


def require(condition: object, message: str) -> None:
    """Raise :class:`ManifestError` with ``message`` unless ``condition``."""
    if not condition:
        raise ManifestError(message)


def mapping(value: object, subject: str) -> dict[str, object]:
    """Return ``value`` as a mapping, treating an absent value as empty."""
    if value is None:
        return {}
    require(isinstance(value, dict), f"{subject} must be a mapping")
    return dict(value)  # type: ignore[call-overload]


def string(value: object, subject: str) -> str:
    """Return ``value`` if it is a string."""
    require(isinstance(value, str), f"{subject} must be a string")
    return value  # type: ignore[return-value]


def optional_string(block: cabc.Mapping[str, object], key: str, subject: str) -> None:
    """Reject a managed optional string that is not one, or is blank."""
    if (value := block.get(key)) is not None:
        text = string(value, f"{subject}.{key}")
        require(text.strip(), f"{subject}.{key} must not be empty when provided")


def optional_strings(block: cabc.Mapping[str, object], key: str, subject: str) -> None:
    """Reject a managed optional list that is not a list of strings."""
    value = block.get(key)
    require(
        value is None
        or (isinstance(value, list) and all(isinstance(item, str) for item in value)),
        f"{subject}.{key} must be a list of strings",
    )


def check_user_scope(block: cabc.Mapping[str, object], subject: str) -> None:
    """Reject a scope the playbook cannot deploy either.

    The role passes no ``project_dir``, so its modules fail on any scope
    other than ``user``.
    """
    scope = block.get("scope", "user")
    require(scope in (None, "user"), f"{subject}.scope must be 'user', got {scope!r}")
