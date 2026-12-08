"""Executable checks for the Weave skill's gate-a-rebase-before-the-branch-moves procedure.

The documented start, continuation, and finish blocks are extracted from
`SKILL.md` and driven against real repositories, so the procedure must stop for
review after every replayed commit, refuse to move the branch over a commit
that never passed the gate, and survive a `/bin/sh` that drops exported bash
functions.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from weave_review_support import (
    GatedRebaseRun,
    commit,
    git,
    init_repository,
    run_gated_rebase,
)

HUNK_HEADER = re.compile(r"^@@ -\d+(,\d+)? \+\d+(,\d+)? @@", re.M)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Create a repository with two files and a base commit."""
    return init_repository(tmp_path / "repository")


def _two_commit_fixture(repository: Path, *, collide: bool = False) -> dict[str, str]:
    """Add a two-commit feature branch and a diverged main; return the inputs."""
    branch_base = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "-b", "feat")
    (repository / "a.txt").write_text("one\nTWO\nthree\n", encoding="utf-8")
    commit(repository, "edit a")
    (repository / "g2").write_text("g2\n", encoding="utf-8")
    commit(repository, "add g2")
    old_head = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "main")
    if collide:
        (repository / "a.txt").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    (repository / "m").write_text("m\n", encoding="utf-8")
    target = commit(repository, "main moves")
    git(repository, "checkout", "-q", "feat")
    return {"BRANCH_BASE": branch_base, "OLD_HEAD": old_head, "TARGET": target}


def _identical_run_fixture(repository: Path) -> dict[str, str]:
    """Edit inside a run of sixteen identical lines while main lengthens the run."""
    run = ["x"] * 16
    (repository / "run.txt").write_text(
        "\n".join(["head", *run, "tail"]) + "\n", encoding="utf-8"
    )
    branch_base = commit(repository, "run of sixteen")
    git(repository, "checkout", "-q", "-b", "feat")
    edited = run.copy()
    edited[9] = "y"
    (repository / "run.txt").write_text(
        "\n".join(["head", *edited, "tail"]) + "\n", encoding="utf-8"
    )
    old_head = commit(repository, "edit inside the run")
    git(repository, "checkout", "-q", "main")
    (repository / "run.txt").write_text(
        "\n".join(["head", *run, "x", "tail"]) + "\n", encoding="utf-8"
    )
    target = commit(repository, "main lengthens the run")
    git(repository, "checkout", "-q", "feat")
    return {"BRANCH_BASE": branch_base, "OLD_HEAD": old_head, "TARGET": target}


def test_gated_rebase_leaves_the_branch_alone_when_a_commit_fails(
    repository: Path,
) -> None:
    """A failing gate stops the rebase, and the finish step refuses to run."""
    inputs = _two_commit_fixture(repository)

    result = run_gated_rebase(repository, "test ! -e g2", inputs)

    assert "review stop:" not in result.stop_messages[-1], (
        "a gate failure must not present itself as a review stop"
    )
    assert result.finish.returncode != 0, "the finish must refuse mid-rebase"
    assert git(repository, "rev-parse", "feat") == inputs["OLD_HEAD"], (
        "the real branch must not move while any replayed commit is ungated"
    )


def test_gated_rebase_refuses_a_commit_continued_past_its_gate(
    repository: Path,
) -> None:
    """Continuing past a gate failure cannot smuggle the commit onto the branch."""
    inputs = _two_commit_fixture(repository)

    result = run_gated_rebase(
        repository, "test ! -e g2", inputs, continue_past_gate_failures=True
    )

    assert result.finish.returncode != 0, result.finish.stderr
    assert "never passed the gate" in result.finish.stderr
    assert git(repository, "rev-parse", "feat") == inputs["OLD_HEAD"]


def test_gated_rebase_stops_for_review_after_every_replay(repository: Path) -> None:
    """Each replay is gated and stopped for review; then the branch moves."""
    inputs = _two_commit_fixture(repository)
    log = repository.parent / "gate.log"

    result = run_gated_rebase(repository, f"echo gated >> {log}", inputs)

    assert result.review_stops == 2, result.stop_messages
    assert all(HUNK_HEADER.search(stop) for stop in result.review_stop_messages), (
        "every review stop must show the replay's hunks with their line numbers"
    )
    assert log.read_text(encoding="utf-8").count("gated") == 2, (
        "the gate must have run once per replayed commit"
    )
    assert result.finish.returncode == 0, result.finish.stderr
    assert git(repository, "rev-parse", "feat") != inputs["OLD_HEAD"]
    git(repository, "merge-base", "--is-ancestor", inputs["TARGET"], "feat")


def test_gated_rebase_reports_a_replay_that_differs_from_its_commit(
    repository: Path,
) -> None:
    """A replay whose applied change differs from its source commit says so."""
    inputs = _two_commit_fixture(repository, collide=True)

    result = run_gated_rebase(repository, "true", inputs)

    assert "changed_lines differs" in result.review_stop_messages[0], (
        result.stop_messages
    )
    assert result.review_stops == 2


def test_gated_rebase_stops_even_when_the_comparison_cannot_place_an_edit(
    repository: Path,
) -> None:
    """A matching comparison inside an identical run still stops for review."""
    inputs = _identical_run_fixture(repository)

    result = run_gated_rebase(repository, "true", inputs)

    assert result.review_stops == 1, result.stop_messages
    stop = result.review_stop_messages[0]
    assert "changed_lines matches" in stop, (
        "the fixture must be one the comparison alone would have passed"
    )
    assert "does not prove placement" in stop
    assert HUNK_HEADER.search(stop), "the reviewer needs the applied line numbers"


def _stop_showing(result: GatedRebaseRun, added_line: str) -> str:
    """Return the one review stop whose hunks add `added_line`."""
    stops = [s for s in result.review_stop_messages if f"\n+{added_line}\n" in s]
    assert len(stops) == 1, result.stop_messages
    return stops[0]


def test_gated_rebase_names_the_source_when_an_earlier_commit_is_skipped(
    repository: Path,
) -> None:
    """A commit Git skips as already applied does not shift the pairing."""
    inputs = _two_commit_fixture(repository)
    first, second = git(
        repository, "rev-list", "--reverse", f"{inputs['BRANCH_BASE']}..feat"
    ).split()
    git(repository, "checkout", "-q", "main")
    git(repository, "cherry-pick", first)
    inputs["TARGET"] = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "feat")

    result = run_gated_rebase(repository, "true", inputs)

    stop = _stop_showing(result, "g2")
    assert second in stop, "the stop must name the commit that produced the replay"
    assert first not in stop
    assert result.finish.returncode == 0, result.finish.stderr


def test_gated_rebase_quotes_a_temporary_path_with_a_space(
    repository: Path, tmp_path: Path
) -> None:
    """The review script still runs when its path needs shell quoting."""
    inputs = _two_commit_fixture(repository)
    spaced = tmp_path / "temporary files"
    spaced.mkdir()

    result = run_gated_rebase(repository, "true", inputs, tmpdir=spaced)

    assert result.review_stops == 2, result.stop_messages
    assert result.finish.returncode == 0, result.finish.stderr


def test_gated_rebase_moves_the_branch_only_at_the_finish(repository: Path) -> None:
    """`rebase.updateRefs` cannot move the branch ahead of the compare-and-swap."""
    inputs = _two_commit_fixture(repository)
    git(repository, "config", "rebase.updateRefs", "true")

    result = run_gated_rebase(repository, "true", inputs)

    assert result.finish.returncode == 0, result.finish.stderr
    git(repository, "merge-base", "--is-ancestor", inputs["TARGET"], "feat")


def test_gated_rebase_replays_only_the_branch_above_a_stacked_parent(
    repository: Path,
) -> None:
    """An inherited parent series is neither replayed nor paired with a stop."""
    git(repository, "checkout", "-q", "-b", "parent")
    (repository / "p").write_text("p\n", encoding="utf-8")
    commit(repository, "parent change")
    inputs = _two_commit_fixture(repository)

    result = run_gated_rebase(repository, "true", inputs)

    assert result.review_stops == 2, result.stop_messages
    first, second = git(
        repository, "rev-list", "--reverse", f"{inputs['BRANCH_BASE']}..{inputs['OLD_HEAD']}"
    ).split()
    assert second in _stop_showing(result, "g2")
    assert first in _stop_showing(result, "TWO")
    assert result.finish.returncode == 0, result.finish.stderr
    assert git(repository, "rev-list", "--count", f"{inputs['TARGET']}..feat") == "2"


def _chain_fixture(repository: Path, length: int) -> dict[str, str]:
    """Add a `length`-commit branch, each commit adding `f<i>`; main diverges."""
    branch_base = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "-b", "feat")
    for index in range(length):
        (repository / f"f{index}").write_text(f"{index}\n", encoding="utf-8")
        commit(repository, f"add f{index}")
    old_head = git(repository, "rev-parse", "HEAD")
    git(repository, "checkout", "-q", "main")
    (repository / "m").write_text("m\n", encoding="utf-8")
    target = commit(repository, "main moves")
    git(repository, "checkout", "-q", "feat")
    return {"BRANCH_BASE": branch_base, "OLD_HEAD": old_head, "TARGET": target}


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    length=st.integers(min_value=2, max_value=4),
    data=st.data(),
    continue_past=st.booleans(),
)
def test_gated_rebase_moves_the_branch_only_when_every_replay_passes(
    length: int,
    data: st.DataObject,
    continue_past: bool,  # noqa: FBT001 - Hypothesis parameter.
) -> None:
    """For any chain and failing replay, the branch moves only if none failed.

    Replay `failing` adds `f<failing>`, which the gate rejects from then on, so
    every later replay fails too. With no failure, each replay stops once for
    review; otherwise the branch stays at `OLD_HEAD`, even for an operator who
    continues past the gate.
    """
    failing = data.draw(st.none() | st.integers(min_value=0, max_value=length - 1))
    gate = "true" if failing is None else f"test ! -e f{failing}"
    with tempfile.TemporaryDirectory() as directory:
        repository = init_repository(Path(directory) / "repository")
        inputs = _chain_fixture(repository, length)

        result = run_gated_rebase(
            repository, gate, inputs, continue_past_gate_failures=continue_past
        )
        branch = git(repository, "rev-parse", "feat")

    if failing is None:
        assert result.review_stops == length, result.stop_messages
        assert result.finish.returncode == 0, result.finish.stderr
        assert branch != inputs["OLD_HEAD"]
    else:
        assert result.review_stops == failing, result.stop_messages
        assert result.finish.returncode != 0
        assert branch == inputs["OLD_HEAD"]


def test_gated_rebase_records_a_replay_amended_during_recovery(
    repository: Path,
) -> None:
    """Amending a replay's message to pass the gate keeps it the same replay."""
    inputs = _two_commit_fixture(repository)
    gate = "test ! -e g2 || git log -1 --format=%B | grep -qx 'Checked: yes'"
    recovery = (
        "git commit -q --amend -m 'add g2' -m 'Checked: yes'\n"
        'sh -c "$REPLAY_STEP"\n'
    )

    result = run_gated_rebase(repository, gate, inputs, recovery=recovery)

    assert "produced no new commit" not in "".join(result.stop_messages)
    assert result.review_stops == 2, result.stop_messages
    assert result.finish.returncode == 0, result.finish.stderr
    assert "Checked: yes" in git(repository, "log", "-1", "--format=%B", "feat")


def test_gated_rebase_stops_when_a_step_finds_no_new_commit(repository: Path) -> None:
    """Rerunning the step on an already-recorded replay is not a new replay."""
    inputs = _two_commit_fixture(repository)
    gate = "test ! -e g2 || git log -1 --format=%B | grep -qx 'Checked: yes'"
    recovery = (
        "git commit -q --amend -m 'add g2' -m 'Checked: yes'\n"
        'sh -c "$REPLAY_STEP"\n'
        'sh -c "$REPLAY_STEP"\n'
    )

    result = run_gated_rebase(repository, gate, inputs, recovery=recovery)

    rerun = [s for s in result.stop_messages if "produced no new commit" in s]
    assert len(rerun) == 1, result.stop_messages
    assert result.finish.returncode == 0, result.finish.stderr
