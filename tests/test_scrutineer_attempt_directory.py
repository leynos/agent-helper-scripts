"""Verification files a run's evidence under the attempt it learns.

A monitoring assignment does not start with an attempt number: it learns one
from the verification read. These tests run that workflow from the start, with
a fake ``gh``; nothing reaches GitHub.
"""

from __future__ import annotations

import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from subagent_manifest import load_subagent_entry
from test_scrutineer_scripts import _environment, _fake_gh, _run

if typ.TYPE_CHECKING:
    import subprocess
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

_RUN = (
    '{"databaseId":7,"headSha":"head1","event":"push","status":"completed",'
    '"conclusion":"failure","attempt":3}'
)
_GH = f"""\
case "$*" in
  *--log-failed*) echo 'job\tstep\tboom' ;;
  "run watch"*) ;;
  *) echo '{_RUN}' ;;
esac
"""


def _script(
    tmp_path: Path, name: str, *arguments: str
) -> subprocess.CompletedProcess[str]:
    """Run one script with the options every run-scoped step takes."""
    state = tmp_path / "assignment"
    state.mkdir(exist_ok=True)
    return _run(
        SCRIPTS_DIR / name,
        [
            "--repo",
            "octo/example",
            "--run-id",
            "7",
            "--state-dir",
            str(state),
            *arguments,
        ],
        _environment(tmp_path),
    )


def _verify(tmp_path: Path, body: str = _GH) -> dict[str, str]:
    """Verify run 7 into the assignment bundle and return the printed fields."""
    _fake_gh(tmp_path / "bin", body)
    root = tmp_path / "assignment"
    root.mkdir(exist_ok=True)
    completed = _script(
        tmp_path,
        "scrutineer-verify-run",
        "--expected-sha",
        "head1",
        "--attempt-root",
        str(root),
    )
    assert completed.returncode == 0, outcome(tmp_path, completed)
    return dict(line.split("=", 1) for line in completed.stdout.splitlines())


def test_a_run_is_followed_from_no_attempt_number_to_its_log(
    tmp_path: Path,
) -> None:
    """Verification names the attempt and its directory; the steps use both."""
    verified = _verify(tmp_path)

    bundle = tmp_path / "assignment" / "run-7-attempt-3"
    assert verified == {
        "candidate_state": "verified",
        "attempt": "3",
        "bundle_dir": str(bundle),
    }, outcome(
        tmp_path,
        None,
        "the verified attempt must name its state, attempt and bundle directory",
    )
    where = ("--bundle-dir", verified["bundle_dir"])
    attempt = ("--attempt", verified["attempt"])
    for name, extra in (
        ("scrutineer-watch-run", ("--deadline", "4102444800")),
        ("scrutineer-snapshot-attempt", attempt),
        ("scrutineer-recheck-attempt", attempt),
        ("scrutineer-failed-log", attempt),
    ):
        completed = _script(tmp_path, name, *where, *extra)
        assert completed.returncode == 0, outcome(
            tmp_path,
            completed,
            (name, completed.stderr),
        )

    for evidence in (
        "candidate.json",
        "candidate-identity.txt",
        "run.json",
        "failed.log",
    ):
        assert (bundle / evidence).is_file(), outcome(
            tmp_path,
            completed,
            evidence,
        )
    directories = [p.name for p in (tmp_path / "assignment").iterdir() if p.is_dir()]
    assert directories == ["run-7-attempt-3"], outcome(
        tmp_path,
        completed,
        "the attempt must be filed under run-7-attempt-3 and nothing else",
    )


def test_verifying_an_attempt_again_keeps_the_earlier_evidence(
    tmp_path: Path,
) -> None:
    """A second observation of one attempt gets its own directory."""
    first = _verify(tmp_path)
    marker = tmp_path / "assignment" / "run-7-attempt-3" / "failed.log"
    marker.write_text("earlier\n")

    second = _verify(tmp_path)

    assert second["bundle_dir"] == f"{first['bundle_dir']}.2", outcome(
        tmp_path,
        None,
        "a second verification must file its evidence in a bundle directory suffixed .2",
    )
    assert marker.read_text() == "earlier\n", outcome(
        tmp_path,
        None,
        "a second verification must keep the earlier evidence unchanged",
    )


def test_an_unread_run_keeps_its_evidence_without_an_attempt(
    tmp_path: Path,
) -> None:
    """With no attempt number the evidence stays in the per-run directory."""
    verified = _verify(tmp_path, "echo 'HTTP 502' >&2; exit 1\n")

    assert verified["candidate_state"] == "run-unread", outcome(
        tmp_path,
        None,
        "an unread run must be reported with candidate state run-unread",
    )
    assert verified["attempt"] == "", outcome(
        tmp_path,
        None,
        "an unread run must have no attempt number",
    )
    assert "run-7-verify-" in verified["bundle_dir"], outcome(
        tmp_path,
        None,
        "an unread run must keep its evidence in a run-7-verify- directory",
    )
    kept = sorted(p.name for p in (tmp_path / "assignment").iterdir())
    assert len(kept) == 1, outcome(
        tmp_path,
        None,
        kept,
    )
    assert (tmp_path / "assignment" / kept[0] / "verification.incomplete").is_file(), (
        outcome(
            tmp_path,
            None,
            "an unread run must keep verification.incomplete beside its evidence",
        )
    )


@pytest.mark.parametrize(
    "arguments",
    [(), ("--bundle-dir", ".", "--attempt-root", ".")],
    ids=("neither", "both"),
)
def test_verification_takes_exactly_one_place_to_write(
    tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    """``--bundle-dir`` and ``--attempt-root`` are alternatives."""
    completed = _script(
        tmp_path, "scrutineer-verify-run", "--expected-sha", "head1", *arguments
    )

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert "--attempt-root" in completed.stderr, outcome(
        tmp_path,
        completed,
        "--bundle-dir and --attempt-root are alternatives; the usage error must name "
        f"--attempt-root: {completed.stderr}",
    )


def test_the_instructions_verify_before_naming_an_attempt_directory() -> None:
    """The agent passes the bundle root and takes both values from the script."""
    instructions = " ".join(
        str(load_subagent_entry("scrutineer")["instructions"]).split()
    )

    assert '--attempt-root "$assignment_bundle_dir"' in instructions, (
        "the instructions must verify with --attempt-root before naming an attempt "
        "directory"
    )
    assert "Create a separate `run-<id>-attempt-<n>`" not in instructions, (
        "the instructions must not tell the agent to create its own attempt directory"
    )
