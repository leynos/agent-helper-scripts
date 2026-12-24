"""Antigravity (``agy``): the rules, settings and file of its provider block.

``manifest.py`` calls :func:`parse` and ``install.py`` calls :func:`render`,
which writes ``~/.gemini/config/agents/<slug>.md`` through ``render.py``. The
pinned playbook has no counterpart.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from pathlib import Path

from .. import render as writers
from ..model import FILE_SLUG, Agent, ManifestError, file_slug, require

_KEYS = frozenset({"enabled", "model"})
_MODELS = ("inherit", "flash", "pro")


@dataclasses.dataclass(frozen=True, slots=True)
class Settings:
    """What an Antigravity agent file takes beyond the neutral fields."""

    model: str | None = None


def parse(agent: Agent, block: cabc.Mapping[str, object], subject: str) -> Settings:
    """Check the block of an agent and return its settings."""
    if unknown := sorted(set(block) - _KEYS):
        msg = f"{subject} has unknown fields: {', '.join(unknown)}"
        raise ManifestError(msg)
    model = block.get("model")
    require(
        model is None or model in _MODELS,
        f"{subject}.model must be one of {', '.join(_MODELS)}, got {model!r}",
    )
    require(
        FILE_SLUG.fullmatch(file_slug(agent)),
        f"{subject}: slug must be a file name, got {file_slug(agent)!r}",
    )
    if agent.state == "present":
        require(agent.description.strip(), f"{subject}: description is required")
    return Settings(model=model)  # type: ignore[arg-type]


def render(agent: Agent, _home: Path) -> str:
    """Render ``~/.gemini/config/agents/<slug>.md``.

    ``tools`` is never written: agy's documentation warns that an unknown tool
    name can hang the subagent, so the other CLIs' names must not reach it.
    """
    managed = {
        "name": agent.name,
        "description": agent.description,
        "model": agent.providers["agy"].model,  # type: ignore[attr-defined]
        "mainAgent": False,
        "subagent": True,
    }
    front = {key: value for key, value in managed.items() if value is not None}
    return writers.markdown(front, agent.instructions)
