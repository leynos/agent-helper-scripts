"""Read the commands and examples the scratch skill publishes, for its tests."""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / "skills" / "scratch"
SKILL_PATH = SKILL_ROOT / "SKILL.md"
LAYOUT_PATH = SKILL_ROOT / "references" / "layout.md"


def shell_commands() -> list[str]:
    """Return the skill's shell lines with their continuations joined.

    Returns
    -------
    list of str
        One entry for each command line in the skill's ``shell`` blocks.
    """
    skill = SKILL_PATH.read_text(encoding="utf-8")
    blocks = re.findall(r"```shell\n(.*?)```", skill, re.DOTALL)
    return "".join(blocks).replace("\\\n", " ").splitlines()


def inline_commands() -> list[str]:
    """Return the ``git scratch`` commands quoted in the skill's prose.

    Returns
    -------
    list of str
        Each inline code span that starts with ``git scratch``.
    """
    prose = " ".join(SKILL_PATH.read_text(encoding="utf-8").split())
    return re.findall(r"`(git scratch [^`]+)`", prose)


def root_assignment() -> str:
    """Return the documented lines that set ``$root``.

    Returns
    -------
    str
        The shell block's lines from the ``read`` of Git's first worktree
        record to the last assignment to ``root``.
    """
    lines = shell_commands()
    start = next(i for i, line in enumerate(lines) if line.startswith("IFS= read "))
    end = max(i for i, line in enumerate(lines) if line.startswith("root="))
    return "\n".join(lines[start : end + 1])


def manifest_example_text() -> str:
    """Return the layout contract's ``scratch.toml`` example as written.

    Returns
    -------
    str
        The body of the contract's first ``toml`` block.
    """
    layout = LAYOUT_PATH.read_text(encoding="utf-8")
    match = re.search(r"```toml\n(?P<example>.*?)```", layout, re.DOTALL)
    assert match, "the layout contract must contain a scratch.toml example"
    return match.group("example")


def clean_environment(home: Path) -> dict[str, str]:
    """Build the environment for work in a temporary repository.

    Parameters
    ----------
    home : Path
        Directory to use as ``HOME``.

    Returns
    -------
    dict of str to str
        The caller's environment without the variables Git treats as local to
        one repository, without ``BASH_ENV``, and without user or system Git
        configuration.
    """
    local = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    dropped = {*local, "BASH_ENV"}
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    return env | {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def probe_root(
    cwd: Path, env: Mapping[str, str], shell: str = "bash"
) -> subprocess.CompletedProcess[str]:
    """Run the documented ``$root`` lines and print the result.

    Parameters
    ----------
    cwd : Path
        Directory to run in.
    env : Mapping of str to str
        Environment for the shell.
    shell : str, optional
        ``bash`` or ``zsh``; neither reads startup files.

    Returns
    -------
    subprocess.CompletedProcess of str
        The finished shell, with ``$root`` on standard output if it was set.
    """
    options = ["-f"] if shell == "zsh" else ["--noprofile", "--norc"]
    return subprocess.run(
        [shell, *options, "-c", f'{root_assignment()}\nprintf %s "$root"'],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def make_linked_worktree(
    main: Path, linked: Path, *, env: Mapping[str, str], bare: bool = False
) -> None:
    """Create a repository with one linked worktree.

    A bare repository gets its seed commit through the linked worktree, which
    is added as an orphan branch.

    Parameters
    ----------
    main : Path
        Where to create the main checkout or bare repository.
    linked : Path
        Where to add the linked worktree.
    env : Mapping of str to str
        Environment for Git, normally from :func:`clean_environment`.
    bare : bool, optional
        Create ``main`` as a bare repository.

    Raises
    ------
    subprocess.CalledProcessError
        If Git cannot create the repository or the worktree.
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
