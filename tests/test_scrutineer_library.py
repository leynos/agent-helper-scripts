"""Functions of the ``scrutineer-*`` libraries called one at a time.

The option parser's two less travelled paths, the list of tracked children that
the exit trap stops, and the contract of the query functions: they change no
file, and the quota probe says when it failed. The rate-limit rules are covered
by ``test_scrutineer_rate_limit_properties``.
"""

from __future__ import annotations

import shlex
import subprocess
import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import BASH, _bundle, _environment, _fake_gh

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)


def _library(tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a shell that has sourced the three libraries."""
    bundle = shlex.quote(str(_bundle(tmp_path)))
    sources = "".join(
        f". {shlex.quote(str(SCRIPTS_DIR / f'scrutineer-{name}'))}\n"
        for name in ("common", "rate-limit", "checks")
    )
    preamble = (
        f"set -euo pipefail\n{sources}"
        f"scrutineer_script=test\nstatus_state_dir={bundle}\n"
        f"repo=octo/example\nbundle_dir=$status_state_dir\n"
    )
    return subprocess.run(  # noqa: S603 - fixed test script.
        [BASH, "-c", preamble + script],
        env=_environment(tmp_path),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


def test_forgetting_a_child_keeps_the_others(tmp_path: Path) -> None:
    """The exit trap must still know every child that has not been joined."""
    completed = _library(
        tmp_path,
        "scrutineer_track 11\nscrutineer_track 22\nscrutineer_track 33\n"
        'scrutineer_forget 22\necho "${scrutineer_children[*]}"\n',
    )

    assert completed.stdout == "11 33\n", outcome(tmp_path, completed)


def test_an_accepted_option_with_no_meaning_is_refused(tmp_path: Path) -> None:
    """A script cannot accept a name the parser does not set."""
    completed = _library(tmp_path, 'scrutineer_parse_options "nonsense" --nonsense 1\n')

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert "unknown option: --nonsense" in completed.stderr, outcome(
        tmp_path,
        completed,
        "an option the parser does not set must be refused as unknown: "
        f"{completed.stderr}",
    )


def test_an_option_may_carry_its_value_after_an_equals_sign(
    tmp_path: Path,
) -> None:
    """``--name=value`` sets the same input as ``--name value``."""
    completed = _library(
        tmp_path,
        'scrutineer_parse_options "expected-checks" --expected-checks=a=b\n'
        'echo "$expected_checks_file"\n',
    )

    assert completed.stdout == "a=b\n", outcome(tmp_path, completed)


#: One call of every function whose name asks a question.
_QUERIES = (
    "rate_limit_reported pr.json",
    "now_epoch",
    "now_epoch_ns",
    "artefact_stamp",
    "read_seconds 30 4102444800",
    "status_gate_active",
    "parse_rate_limit pr.json",
    "rate_limit_policy 100 5 200 '0 300' 0",
    "fetch_rate_limit_state core 0 100",
    "expected_entry_present pr.json CI",
    "provider_entry_present pr.json CI",
    "live_candidate_matches pr.json head1 base1",
    "expected_checks_need_provider expected.txt",
    "decide_checkpoint",
    "decide_confirmation",
    "candidate_identity 0 head1 push 1 head1",
    "compare_identity 0 head1 head1",
)


@pytest.mark.parametrize("query", _QUERIES, ids=lambda query: query.split()[0])
def test_query_functions_leave_state_unchanged(tmp_path: Path, query: str) -> None:
    """Asking changes neither the evidence nor the shared scheduling state."""
    bundle = _bundle(tmp_path)
    (bundle / "status-check.recovery-due").write_text("core\n0\n")
    (bundle / "status-check.backoff").write_text("1\n")
    (bundle / "expected.txt").write_text("CI\n")
    (bundle / "pr.json").write_text(
        '{"headRefOid":"head1","baseRefOid":"base1","statusCheckRollup":[]}\n'
    )
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in bundle.iterdir()}

    observed = "".join(
        f"dc_{name}=''\n"
        for name in (
            "reconcile",
            "live_head",
            "live_base",
            "expected_head",
            "expected_base",
            "provider_result",
            "terminal",
            "confirm_result",
            "confirm_head",
            "confirm_base",
            "confirm_terminal",
        )
    )
    completed = _library(
        tmp_path, f'cd "$bundle_dir"\n{observed}{query} >/dev/null || :\n'
    )

    after = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in bundle.iterdir()}
    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert after == before, outcome(
        tmp_path,
        completed,
        f"{query} changed the bundle",
    )


@pytest.mark.parametrize(("answer", "status"), [("exit 1", 1), ("echo '5 9'", 0)])
def test_the_quota_probe_says_when_it_failed(
    tmp_path: Path, answer: str, status: int
) -> None:
    """A failed probe is not the same as a quota that says nothing."""
    _fake_gh(tmp_path / "bin", answer + "\n")

    completed = _library(
        tmp_path,
        "status=0\nfetch_rate_limit_state core 0 100 || status=$?\n"
        'echo "$status:$probe_state"\n',
    )

    state = "5 9" if status == 0 else ""
    assert completed.stdout == f"{status}:{state}\n", outcome(tmp_path, completed)
    assert list(_bundle(tmp_path).iterdir()) == [], outcome(
        tmp_path,
        completed,
        "the probe writes nothing",
    )


def test_an_unknown_recovery_status_ends_the_script(tmp_path: Path) -> None:
    """A caller handles the documented statuses and no others."""
    completed = _library(tmp_path, "report_rate_limit_recovery 7\necho reached\n")

    assert completed.returncode == 7, outcome(tmp_path, completed)
    assert completed.stdout == "", outcome(
        tmp_path,
        completed,
        "nothing may run after the fault",
    )
