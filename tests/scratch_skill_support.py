"""Read the commands and examples the scratch skill publishes, for its tests."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / "skills" / "scratch"
SKILL_PATH = SKILL_ROOT / "SKILL.md"
LAYOUT_PATH = SKILL_ROOT / "references" / "layout.md"


def shell_commands() -> list[str]:
    """Return the skill's shell lines with their continuations joined."""
    skill = SKILL_PATH.read_text(encoding="utf-8")
    blocks = re.findall(r"```shell\n(.*?)```", skill, re.DOTALL)
    return "".join(blocks).replace("\\\n", " ").splitlines()


def inline_commands() -> list[str]:
    """Return the ``git scratch`` commands quoted in the skill's prose."""
    prose = " ".join(SKILL_PATH.read_text(encoding="utf-8").split())
    return re.findall(r"`(git scratch [^`]+)`", prose)


def root_assignment() -> str:
    """Return the documented line that sets ``$root``."""
    return next(line for line in shell_commands() if line.startswith("root="))


def manifest_example_text() -> str:
    """Return the layout contract's ``scratch.toml`` example as written."""
    layout = LAYOUT_PATH.read_text(encoding="utf-8")
    match = re.search(r"```toml\n(?P<example>.*?)```", layout, re.DOTALL)
    assert match, "the layout contract must contain a scratch.toml example"
    return match.group("example")


def make_linked_worktree(
    main: Path, linked: Path, *, bare: bool = False, env: Mapping[str, str] | None = None
) -> None:
    """Create a repository at ``main`` with one linked worktree at ``linked``.

    A bare repository gets its seed commit through the linked worktree, which
    is added as an orphan branch.
    """
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    seed = [*identity, "commit", "-q", "--allow-empty", "-m", "seed"]
    if bare:
        commands = [
            ["init", "-q", "--bare", str(main)],
            ["-C", str(main), "worktree", "add", "-q", "--orphan", "-b", "topic", str(linked)],
            ["-C", str(linked), *seed],
        ]
    else:
        commands = [
            ["init", "-q", str(main)],
            ["-C", str(main), *seed],
            ["-C", str(main), "worktree", "add", "-q", str(linked)],
        ]
    for command in commands:
        subprocess.run(["git", *command], check=True, env=env)
