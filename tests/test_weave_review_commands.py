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
import sys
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
    """Return a minimal environment, as on a CI runner, free of Git configuration.

    Starting from nothing but `PATH` and `HOME` keeps an exported shell
    function, or any other ambient state, from satisfying a documented step
    that should be self-contained.
    """
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", os.devnull),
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


def _documented_rebase_gate() -> str:
    """Extract the skill's gate-before-the-branch-moves procedure."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    blocks = [b for b in re.findall(r"```bash\n(.*?)```", text, re.S) if "--detach" in b]
    assert len(blocks) == 1, "the skill must document one gated-rebase procedure"
    return blocks[0]


def _gated_rebase_fixture(repository: Path, *, collide: bool = False) -> dict[str, str]:
    """Add a two-commit feature branch and a diverged main; return the inputs."""
    branch_base = _git(repository, "rev-parse", "HEAD")
    _git(repository, "checkout", "-q", "-b", "feat")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    _commit(repository, "edit a")
    (repository / "g2").write_text("g2\n", encoding="utf-8")
    _commit(repository, "add g2")
    old_head = _git(repository, "rev-parse", "HEAD")
    _git(repository, "checkout", "-q", "main")
    if collide:
        (repository / "a.txt").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    (repository / "m").write_text("m\n", encoding="utf-8")
    target = _commit(repository, "main moves")
    _git(repository, "checkout", "-q", "feat")
    return {"BRANCH_BASE": branch_base, "OLD_HEAD": old_head, "TARGET": target}


def _function_free_bash(directory: Path) -> Path:
    """Write a `bash` shim that drops exported shell functions; return its directory.

    Git runs each `--exec` step through `/bin/sh`. Where that is dash, as on
    Debian and Ubuntu runners, the `BASH_FUNC_*` variables `export -f` creates
    are discarded, so a `bash` started by the step sees no caller function.
    Where `/bin/sh` is bash they survive, which hid the defect locally. Putting
    this shim first on `PATH` reproduces the dash behaviour on every host.
    """
    shim_directory = directory / "function-free-bin"
    shim_directory.mkdir()
    shim = shim_directory / "bash"
    shim.write_text(
        f"#!{sys.executable} -I\n"
        "import os, sys\n"
        "env = {k: v for k, v in os.environ.items() if not k.startswith('BASH_FUNC_')}\n"
        f"os.execve({BASH!r}, ['bash', *sys.argv[1:]], env)\n",
        encoding="utf-8",
    )
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    return shim_directory


def _run_gated_rebase(
    repository: Path, gate: str, inputs: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run the documented procedure with `gate` as the repository's full gate."""
    script = f"{_documented_helper()}\n{_documented_rebase_gate()}"
    env = _env() | {"GATE": gate, "TMPDIR": str(repository.parent)} | inputs
    shim_directory = _function_free_bash(repository.parent)
    env["PATH"] = f"{shim_directory}{os.pathsep}{env['PATH']}"
    return subprocess.run(  # noqa: S603 - fixed interpreter, documented script.
        [BASH, "-c", script],
        cwd=repository,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def test_gated_rebase_leaves_the_branch_alone_when_a_commit_fails(
    repository: Path,
) -> None:
    """A failing gate on any replayed commit stops the rebase and keeps the branch."""
    inputs = _gated_rebase_fixture(repository)

    result = _run_gated_rebase(repository, "test ! -e g2", inputs)

    assert result.returncode != 0, "the failing commit must stop the procedure"
    assert _git(repository, "rev-parse", "feat") == inputs["OLD_HEAD"], (
        "the real branch must not move while any replayed commit is ungated"
    )


def test_gated_rebase_moves_the_branch_after_every_commit_passes(
    repository: Path,
) -> None:
    """Every replayed commit is gated and reviewed, then the branch moves."""
    inputs = _gated_rebase_fixture(repository)
    log = repository.parent / "gate.log"

    result = _run_gated_rebase(repository, f"echo gated >> {log}", inputs)

    assert result.returncode == 0, result.stderr
    assert _git(repository, "rev-parse", "feat") != inputs["OLD_HEAD"]
    _git(repository, "merge-base", "--is-ancestor", inputs["TARGET"], "feat")
    assert log.read_text(encoding="utf-8").count("gated") == 2, (
        "the gate must have run once per replayed commit"
    )


def test_gated_rebase_stops_for_review_when_a_replay_differs_from_its_commit(
    repository: Path,
) -> None:
    """A replay whose applied change differs from its source commit is reviewed."""
    inputs = _gated_rebase_fixture(repository, collide=True)

    result = _run_gated_rebase(repository, "true", inputs)

    assert result.returncode != 0, "a differing replay must stop for review"
    assert "review stop" in result.stderr, "the stop must say it is a review stop"
    assert _git(repository, "rev-parse", "feat") == inputs["OLD_HEAD"], (
        "the real branch must not move past an unreviewed replay"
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
