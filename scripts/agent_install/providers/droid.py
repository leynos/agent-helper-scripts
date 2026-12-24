"""Factory Droid: its rules and file.

Droid has no provider block, so every entry is checked and rendered.
``manifest.py`` calls :func:`check` and ``install.py`` calls :func:`render`,
which writes ``~/.factory/droids/<slug>.md`` through ``render.py``.
"""

from __future__ import annotations

from pathlib import Path

from .. import render as writers
from ..model import FILE_SLUG, Agent, file_slug, require


def check(agent: Agent, subject: str) -> None:
    """Apply the checks of ``factory_droid_droid``."""
    require(
        FILE_SLUG.fullmatch(file_slug(agent)),
        f"{subject}: slug must start with a letter or number, use only letters, "
        "numbers, dots, underscores or hyphens, and not end with a dot",
    )
    if agent.state == "present":
        require(agent.instructions.strip(), f"{subject}: instructions are required")


def render(agent: Agent, _home: Path) -> str:
    """Render ``~/.factory/droids/<slug>.md`` from the neutral fields."""
    managed = {"name": agent.name, "description": agent.description}
    return writers.markdown(writers.ordered(managed, {}), agent.instructions)
