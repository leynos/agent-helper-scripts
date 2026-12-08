"""Executable checks for the Weave skill's `changed_lines` review helper.

The helper is extracted from `SKILL.md` and run against real Git repositories,
so the documented comparison cannot drift from what it claims: it must fail on
a bad revision, keep file and order context, and never run a configured
text-conversion command on repository content.
"""

from __future__ import annotations

import re
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from weave_review_support import changed_lines as _changed_lines
from weave_review_support import commit as _commit
from weave_review_support import git as _git
from weave_review_support import SKILL_PATH, init_repository, minimal_env, run_bash


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Create a repository with two files and a base commit."""
    return init_repository(tmp_path / "repository")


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


def test_changed_lines_ignores_a_pure_line_number_shift(repository: Path) -> None:
    """The same edit at shifted line numbers compares equal."""
    body = "".join(f"line{n}\n" for n in range(1, 21))
    (repository / "a.txt").write_text(body, encoding="utf-8")
    base = _commit(repository, "long file")
    (repository / "a.txt").write_text(
        body.replace("line10\n", "TEN\n"), encoding="utf-8"
    )
    plain = _commit(repository, "edit")
    _git(repository, "checkout", "-q", "-b", "other", base)
    (repository / "a.txt").write_text("zero\n" + body, encoding="utf-8")
    shifted_base = _commit(repository, "shift")
    (repository / "a.txt").write_text(
        "zero\n" + body.replace("line10\n", "TEN\n"), encoding="utf-8"
    )
    shifted = _commit(repository, "edit shifted")

    first = _changed_lines(repository, base, plain)
    second = _changed_lines(repository, shifted_base, shifted)

    assert first.stdout == second.stdout, "line numbers must not cause noise"


@pytest.mark.parametrize("position", [1, 2, 3])
def test_changed_lines_tells_identical_lines_apart(
    repository: Path, position: int
) -> None:
    """Changing a different copy of an identical line is a different change."""
    (repository / "a.txt").write_text("head\nx\nx\nx\ntail\n", encoding="utf-8")
    base = _commit(repository, "identical lines")
    outputs = []
    for index in (1, 2, 3):
        lines = ["head", "x", "x", "x", "tail"]
        lines[index] = "y"
        _git(repository, "checkout", "-q", "-B", f"edit{index}", base)
        (repository / "a.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        outputs.append(_changed_lines(repository, base, _commit(repository, "edit")))

    chosen = outputs[position - 1].stdout
    others = [o.stdout for i, o in enumerate(outputs, start=1) if i != position]
    assert all(chosen != other for other in others), (
        "-U0 with stripped coordinates calls a relocated identical line equal"
    )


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


def test_changed_lines_cannot_place_an_edit_in_a_long_identical_run(
    repository: Path,
) -> None:
    """Document the limit: a match never proves placement."""
    run = ["x"] * 16
    (repository / "a.txt").write_text("\n".join(run) + "\n", encoding="utf-8")
    base = _commit(repository, "run of sixteen")
    outputs = []
    for index in (6, 9):
        edited = run.copy()
        edited[index] = "y"
        _git(repository, "checkout", "-q", "-B", f"run{index}", base)
        (repository / "a.txt").write_text("\n".join(edited) + "\n", encoding="utf-8")
        outputs.append(_changed_lines(repository, base, _commit(repository, "edit")))

    assert outputs[0].stdout == outputs[1].stdout, (
        "the skill documents that matching output does not prove placement"
    )


def _documented_staged_gate() -> str:
    """Extract the skill's gate-exactly-the-staged-content block."""
    blocks = [
        block
        for block in re.findall(r"```bash\n(.*?)```", SKILL_PATH.read_text(), re.S)
        if "STAGED_TREE=" in block
    ]
    assert len(blocks) == 1, "the skill must document one staged-content gate"
    return blocks[0]


def test_staged_gate_sees_the_staged_bytes_not_the_working_tree(
    repository: Path, tmp_path: Path
) -> None:
    """The gate reads the recorded, filtered bytes; unstaged work is untouched."""
    _git(repository, "config", "filter.upper.clean", "tr a-z A-Z")
    _git(repository, "config", "filter.upper.smudge", "cat")
    (repository / ".gitattributes").write_text("*.txt filter=upper\n", encoding="utf-8")
    _commit(repository, "filter")
    (repository / "a.txt").write_text("staged\n", encoding="utf-8")
    _git(repository, "add", "a.txt")
    (repository / "a.txt").write_text("unstaged\n", encoding="utf-8")
    index_before = _git(repository, "ls-files", "-s")
    seen = tmp_path / "seen"
    env = minimal_env() | {"GATE": f"cat a.txt > {seen}", "TMPDIR": str(tmp_path)}

    result = run_bash(repository, _documented_staged_gate(), env)

    assert result.returncode == 0, result.stderr
    assert seen.read_text(encoding="utf-8") == "STAGED\n", (
        "the gate must see the clean-filtered bytes Git will record"
    )
    assert (repository / "a.txt").read_text(encoding="utf-8") == "unstaged\n"
    assert _git(repository, "ls-files", "-s") == index_before
    assert len(_git(repository, "worktree", "list").splitlines()) == 1, (
        "the throwaway worktree must be removed"
    )


def test_staged_gate_rejects_and_keeps_tracked_changes_the_gate_makes(
    repository: Path, tmp_path: Path
) -> None:
    """A gate that regenerates a tracked file fails, and its change is preserved."""
    (repository / "a.txt").write_text("staged\n", encoding="utf-8")
    _git(repository, "add", "a.txt")
    (repository / "b.txt").write_text("operator work\n", encoding="utf-8")
    env = minimal_env() | {"GATE": "echo regenerated > a.txt", "TMPDIR": str(tmp_path)}

    result = run_bash(repository, _documented_staged_gate(), env)

    assert result.returncode != 0, "a stale staged result must not pass the gate"
    patches = list(tmp_path.glob("weave-staged-gate.*/gate-changes.patch"))
    assert len(patches) == 1, result.stderr
    assert "+regenerated" in patches[0].read_text(encoding="utf-8")
    assert str(patches[0]) in result.stderr, "the operator must be told where it is"
    assert (repository / "b.txt").read_text(encoding="utf-8") == "operator work\n"
    assert len(_git(repository, "worktree", "list").splitlines()) == 1


_LINES = st.lists(
    st.text(alphabet="abcdefgh", min_size=1, max_size=6), min_size=8, max_size=24
)
_PROPERTY_SETTINGS = settings(
    max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


def _edit_on_branch(root: Path, base: str, branch: str, edits: dict[str, str]) -> str:
    """Write `edits` on a new `branch` from `base`; return the new commit."""
    _git(root, "checkout", "-q", "-B", branch, base)
    for name, content in edits.items():
        (root / name).write_text(content, encoding="utf-8")
    return _commit(root, branch)


@_PROPERTY_SETTINGS
@given(lines=_LINES, data=st.data())
def test_changed_lines_is_invariant_under_a_pure_shift(
    lines: list[str], data: st.DataObject
) -> None:
    """Lines added well above an edit never change the comparison."""
    index = data.draw(st.integers(min_value=4, max_value=len(lines) - 1))
    prefix = data.draw(st.lists(st.just("Zprefix"), min_size=1, max_size=3))
    edited = [*lines[:index], "EDITED", *lines[index + 1 :]]
    with tempfile.TemporaryDirectory() as directory:
        root = init_repository(Path(directory) / "repository")
        body, shifted = "\n".join(lines) + "\n", "\n".join(prefix + lines) + "\n"
        base = _edit_on_branch(root, "main", "plain-base", {"a.txt": body})
        plain = _edit_on_branch(root, base, "plain", {"a.txt": "\n".join(edited) + "\n"})
        moved = _edit_on_branch(root, "main", "moved-base", {"a.txt": shifted})
        moved_edit = "\n".join(prefix + edited) + "\n"
        shifted_edit = _edit_on_branch(root, moved, "moved", {"a.txt": moved_edit})

        first = _changed_lines(root, base, plain)
        second = _changed_lines(root, moved, shifted_edit)

    assert first.returncode == 0 == second.returncode
    assert first.stdout == second.stdout


@_PROPERTY_SETTINGS
@given(lines=_LINES, data=st.data())
def test_changed_lines_sees_a_reordering_of_added_lines(
    lines: list[str], data: st.DataObject
) -> None:
    """Adding the same two lines in the other order is a different change."""
    index = data.draw(st.integers(min_value=0, max_value=len(lines)))
    with tempfile.TemporaryDirectory() as directory:
        root = init_repository(Path(directory) / "repository")
        base = _edit_on_branch(root, "main", "base", {"a.txt": "\n".join(lines) + "\n"})
        outputs = []
        for name, pair in (("forward", ["X1", "Y2"]), ("backward", ["Y2", "X1"])):
            content = "\n".join([*lines[:index], *pair, *lines[index:]]) + "\n"
            changed = _edit_on_branch(root, base, name, {"a.txt": content})
            outputs.append(_changed_lines(root, base, changed).stdout)

    assert outputs[0] != outputs[1]


@_PROPERTY_SETTINGS
@given(
    lines=_LINES,
    names=st.lists(
        st.text(alphabet="abcdefgh", min_size=1, max_size=6), min_size=2, max_size=2,
        unique=True,
    ),
    data=st.data(),
)
def test_changed_lines_tells_the_same_edit_in_two_files_apart(
    lines: list[str], names: list[str], data: st.DataObject
) -> None:
    """The same edit applied to a different file is a different change."""
    index = data.draw(st.integers(min_value=0, max_value=len(lines) - 1))
    body = "\n".join(lines) + "\n"
    edited = "\n".join([*lines[:index], "EDITED", *lines[index + 1 :]]) + "\n"
    files = [f"{name}.txt" for name in names]
    with tempfile.TemporaryDirectory() as directory:
        root = init_repository(Path(directory) / "repository")
        base = _edit_on_branch(root, "main", "base", dict.fromkeys(files, body))
        outputs = [
            _changed_lines(root, base, _edit_on_branch(root, base, f"e{i}", {f: edited}))
            .stdout
            for i, f in enumerate(files)
        ]

    assert outputs[0] != outputs[1]
