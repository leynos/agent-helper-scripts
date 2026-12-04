"""Executable checks for the Weave skill's review-of-the-result commands.

The skill's `changed_lines` helper is extracted from `SKILL.md` and run against
real Git repositories, so the documented comparison cannot drift from what it
claims: it must fail on a bad revision, keep file and order context, and never
run a configured text-conversion command on repository content.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

GIT = shutil.which("git")
BASH = shutil.which("bash")
SKILL_PATH = (
    Path(__file__).resolve().parents[1] / "skills" / "weave-git-merge" / "SKILL.md"
)

if GIT is None or BASH is None:  # pragma: no cover - repository prerequisites.
    raise RuntimeError("git and bash are required to run the review-command tests")


def _documented_helper() -> str:
    """Extract the `changed_lines` function definition from the skill."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    match = re.search(r"^changed_lines\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert match, "the skill must define the changed_lines helper in a bash block"
    return match.group(0)


def _env() -> dict[str, str]:
    """Return an environment isolated from ambient Git configuration."""
    return os.environ | {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def _git(repository: Path, *args: str) -> str:
    """Run Git in `repository` and return its standard output."""
    return subprocess.run(  # noqa: S603 - absolute executable, controlled arguments.
        [GIT, *args],
        cwd=repository,
        env=_env(),
        text=True,
        capture_output=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    ).stdout.strip()


def _changed_lines(
    repository: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    """Run the documented helper with `args` inside `repository`."""
    script = f"set -u\n{_documented_helper()}\nchanged_lines \"$@\"\n"
    return subprocess.run(  # noqa: S603 - fixed interpreter, documented script.
        [BASH, "-c", script, "bash", *args],
        cwd=repository,
        env=_env(),
        text=True,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def _commit(repository: Path, message: str) -> str:
    """Commit everything and return the new commit id."""
    _git(repository, "add", "-A")
    _git(repository, "commit", "-q", "-m", message)
    return _git(repository, "rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Create a repository with two files and a base commit."""
    root = tmp_path / "repository"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (root / "b.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    _commit(root, "base")
    return root


def test_changed_lines_fails_on_an_invalid_revision(repository: Path) -> None:
    """A failed `git diff` must not read as an empty, identical comparison."""
    result = _changed_lines(repository, "no-such-revision", "HEAD")

    assert result.returncode != 0, "an invalid revision must fail the helper"
    assert result.stdout == "", "a failed diff must not emit partial output"


def test_changed_lines_keeps_file_context(repository: Path) -> None:
    """The same edit in a different file is a different change."""
    base = _git(repository, "rev-parse", "HEAD")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    in_a = _commit(repository, "edit a")
    _git(repository, "checkout", "-q", "-b", "other", base)
    (repository / "b.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    in_b = _commit(repository, "edit b")

    first = _changed_lines(repository, base, in_a)
    second = _changed_lines(repository, base, in_b)

    assert first.returncode == 0 == second.returncode
    assert first.stdout != second.stdout, (
        "pooling changed lines would call a misplaced edit identical"
    )


def test_changed_lines_keeps_order(repository: Path) -> None:
    """Reordered additions are a different change, not an equal one."""
    base = _git(repository, "rev-parse", "HEAD")
    (repository / "a.txt").write_text("one\nX\nY\ntwo\nthree\n", encoding="utf-8")
    forward = _commit(repository, "X then Y")
    _git(repository, "checkout", "-q", "-b", "other", base)
    (repository / "a.txt").write_text("one\nY\nX\ntwo\nthree\n", encoding="utf-8")
    backward = _commit(repository, "Y then X")

    first = _changed_lines(repository, base, forward)
    second = _changed_lines(repository, base, backward)

    assert first.stdout != second.stdout, "sorting would hide an ordering change"


def test_changed_lines_ignores_hunk_line_numbers(repository: Path) -> None:
    """The same edit at shifted line numbers compares equal."""
    base = _git(repository, "rev-parse", "HEAD")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    plain = _commit(repository, "edit")
    _git(repository, "checkout", "-q", "-b", "other", base)
    (repository / "a.txt").write_text("zero\none\ntwo\nthree\n", encoding="utf-8")
    shifted_base = _commit(repository, "shift")
    (repository / "a.txt").write_text("zero\none\nTWO\nthree\n", encoding="utf-8")
    shifted = _commit(repository, "edit shifted")

    first = _changed_lines(repository, base, plain)
    second = _changed_lines(repository, shifted_base, shifted)

    assert first.stdout == second.stdout, "line numbers must not cause noise"


def test_changed_lines_never_runs_a_textconv_command(
    repository: Path, tmp_path: Path
) -> None:
    """A diff driver configured on the host must not execute on repository blobs."""
    marker = tmp_path / "textconv-ran"
    converter = tmp_path / "converter.sh"
    converter.write_text(f"#!/bin/sh\ntouch {marker}\ncat \"$1\"\n", encoding="utf-8")
    converter.chmod(converter.stat().st_mode | stat.S_IXUSR)
    _git(repository, "config", "diff.conv.textconv", str(converter))
    (repository / ".gitattributes").write_text("*.dat diff=conv\n", encoding="utf-8")
    (repository / "x.dat").write_text("before\n", encoding="utf-8")
    base = _commit(repository, "dat")
    (repository / "x.dat").write_text("after\n", encoding="utf-8")
    changed = _commit(repository, "dat edit")

    result = _changed_lines(repository, base, changed)

    assert result.returncode == 0
    assert not marker.exists(), "textconv must be disabled for the audit"
