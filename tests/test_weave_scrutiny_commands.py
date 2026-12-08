"""Executable checks for the Weave skill's scrutiny commands.

The staged-merge comparison and the non-code and literal enumeration are
extracted from `SKILL.md` and run in real repositories, so a broken `--cached`
path or pipeline fails here rather than passing on its wording alone.
"""

from __future__ import annotations

import typing as typ

import pytest
from weave_review_support import (
    commit,
    documented_block,
    git,
    init_repository,
    minimal_env,
    run_bash,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

SETUP_MARKER = "changed_lines() {"
STAGED_MERGE_MARKER = 'changed_lines --cached "$OLD_HEAD"'
NON_CODE_MARKER = "grep -zEv"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Create a repository with two files and a base commit."""
    return init_repository(tmp_path / "repository")


def _run(
    repository: Path, tmp_path: Path, script: str, **inputs: str
) -> typ.Any:  # noqa: ANN401 - subprocess.CompletedProcess[str]
    """Run the skill's setup block, then `script`, with `inputs` exported."""
    env = minimal_env() | {"TMPDIR": str(tmp_path)} | inputs
    return run_bash(repository, f"{documented_block(SETUP_MARKER)}\n{script}", env)


def test_staged_merge_comparison_reads_the_index_not_the_working_tree(
    repository: Path, tmp_path: Path
) -> None:
    """The `--cached` comparison shows a staged edit and never an unstaged one."""
    merge_base = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "-b", "topic")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    target = commit(repository, "topic edits a")
    git(repository, "checkout", "-q", "main")
    (repository / "b.txt").write_text("one\ntwo\nTHREE\n", encoding="utf-8")
    old_head = commit(repository, "main edits b")
    git(repository, "merge", "--no-commit", "--no-ff", "-q", "topic")
    (repository / "a.txt").write_text("one\nTWO-STAGED\nthree\n", encoding="utf-8")
    git(repository, "add", "a.txt")
    (repository / "a.txt").write_text("one\nUNSTAGED\nthree\n", encoding="utf-8")

    result = _run(
        repository,
        tmp_path,
        documented_block(STAGED_MERGE_MARKER),
        MERGE_BASE=merge_base,
        OLD_HEAD=old_head,
        TARGET=target,
    )

    assert "+TWO-STAGED" in result.stdout, result.stderr
    assert "UNSTAGED" not in result.stdout, "the working tree must never be read"
    assert result.returncode == 1, (
        "diff exits 1 for the staged edit the other side never made, not higher"
    )


def _non_code_changeset(repository: Path, paths: dict[str, str]) -> dict[str, str]:
    """Commit `paths` on top of a target commit; return the scrutiny inputs."""
    target = git(repository, "rev-parse", "HEAD")
    for name, content in paths.items():
        (repository / name).write_text(content, encoding="utf-8")
    commit(repository, "change")
    return {"TARGET": target}


def _non_code_listing(repository: Path, tmp_path: Path, inputs: dict[str, str]) -> str:
    """Run the documented completed-operation enumeration; return its listing."""
    block = documented_block(NON_CODE_MARKER)
    result = _run(repository, tmp_path, block, **inputs)
    assert result.returncode in {0, 1}, result.stderr
    return result.stdout


def test_non_code_listing_names_only_non_code_paths(
    repository: Path, tmp_path: Path
) -> None:
    """Markdown and TOML are listed for reading; Python is left to the gate."""
    inputs = _non_code_changeset(
        repository,
        {"notes.md": "# notes\n", "pyproject.toml": "x = 1\n", "code.py": "x = 1\n"},
    )

    listing = _non_code_listing(repository, tmp_path, inputs).split()

    assert sorted(listing) == ["notes.md", "pyproject.toml"]


def test_non_code_listing_prints_nothing_for_a_code_only_change(
    repository: Path, tmp_path: Path
) -> None:
    """An empty non-code list prints nothing, not a quoted empty name."""
    inputs = _non_code_changeset(repository, {"code.py": "x = 1\n"})

    assert _non_code_listing(repository, tmp_path, inputs) == ""


def test_literal_grep_reads_changed_literals_from_the_comparison(
    repository: Path, tmp_path: Path
) -> None:
    """The literal reading aid lists changed lines that carry a literal."""
    inputs = _non_code_changeset(repository, {"code.py": "x = 1\n"})
    sample = tmp_path / "applied-literals"
    sample.write_text("@@\n+timeout = 30\n+name = other\n x = 2\n", encoding="utf-8")
    # The setup block creates APPLIED; fill it as the comparison would.
    script = f'cp -- "$SAMPLE" "$APPLIED"\n{documented_block(NON_CODE_MARKER)}'

    result = _run(repository, tmp_path, script, SAMPLE=str(sample), **inputs)

    assert "+timeout = 30" in result.stdout
    assert "+name = other" not in result.stdout
    assert " x = 2" not in result.stdout, "context lines are not changes"


def test_completed_rebase_comparison_matches_a_clean_replay(
    repository: Path, tmp_path: Path
) -> None:
    """A clean rebase applies exactly the branch's change, and range-diff agrees."""
    branch_base = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "-b", "feat")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    old_head = commit(repository, "edit a")
    git(repository, "checkout", "-q", "main")
    (repository / "b.txt").write_text("one\ntwo\nTHREE\n", encoding="utf-8")
    target = commit(repository, "main edits b")
    git(repository, "checkout", "-q", "feat")
    git(repository, "rebase", "-q", target)

    result = _run(
        repository,
        tmp_path,
        documented_block('changed_lines "$BRANCH_BASE" "$OLD_HEAD"'),
        BRANCH_BASE=branch_base,
        OLD_HEAD=old_head,
        TARGET=target,
    )

    assert result.returncode == 0, result.stderr
    assert "1:" in result.stdout and " = " in result.stdout, (
        "range-diff must pair the replay with its source as unchanged"
    )
    assert "<" not in result.stdout and ">" not in result.stdout, (
        "the comparison must find no difference for a clean replay"
    )


HINT = "# weave: run 'weave explain a.txt' for details"


@pytest.mark.parametrize(
    ("staged", "reported"),
    [
        pytest.param(f"one\nTWO\nthree\n{HINT}\n", True, id="hint-staged"),
        pytest.param("one\nTWO\nthree\n", False, id="clean"),
    ],
)
def test_staged_hint_check_reports_only_an_added_hint_line(
    repository: Path,
    tmp_path: Path,
    staged: str,
    reported: bool,  # noqa: FBT001 - pytest parameter.
) -> None:
    """A staged resolution that still carries the hint line is reported."""
    (repository / "a.txt").write_text(staged, encoding="utf-8")
    git(repository, "add", "a.txt")

    result = _run(repository, tmp_path, documented_block("weave: run 'weave explain"))

    assert (HINT in result.stdout) is reported, result.stderr
