"""One observable outcome for each branch of the waits and the check reads.

The stream wait, the status-only wait, the watcher and the check library came
out of embedded shell, and a traced run showed branches that no test reached.
Each test here drives one of them and states what an agent would see: the stop
reason, the exit status or the file written.

Time is scripted. A stub ``date`` answers ``+%s`` from a file that the fake
``gh`` can move, so a budget can run out between two reads without a wait.
Every ``gh`` is a fake; nothing reaches GitHub.
"""

from __future__ import annotations

import dataclasses
import shlex
import shutil
import subprocess
import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import (
    BASH,
    _bundle,
    _calls,
    _environment,
    _fake_gh,
    _run,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

#: The first reading of the stub clock, and the deadline most runs are given.
START = 1_000_000
END = START + 600

_CHECK = (
    '{"__typename":"CheckRun","name":"CI","status":"COMPLETED",'
    '"conclusion":"SUCCESS","checkSuite":{"app":{"slug":"a","name":"A"}}}'
)
_GRAPHQL = (
    '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":'
    '{"pageInfo":{"hasNextPage":false},"nodes":[' + _CHECK + "]}}}}}}"
)


def _view(head: str = "head1", checks: str = _CHECK) -> str:
    """Return the command that prints one ``gh pr view`` reply."""
    document = (
        f'{{"state":"OPEN","headRefOid":"{head}","baseRefOid":"base1",'
        f'"statusCheckRollup":[{checks}]}}'
    )
    return f"echo {shlex.quote(document)}"


def _checks(run: int = 0) -> str:
    """Return the command that prints one passing ``gh pr checks`` row."""
    url = (
        f"https://github.com/o/r/actions/runs/{run}" if run else "https://ci.example/1"
    )
    return f"printf 'CI\\tpass\\t1s\\t{url}\\t\\n'"


def _tick(to: int) -> str:
    """Return the command that moves the stub clock to ``to``."""
    return f'echo {to} > "$FAKE_DIR/clock"'


def _nth(first: str, later: str, name: str) -> str:
    """Return a command that runs ``first`` once and ``later`` afterwards."""
    return (
        f'if [ -e "$FAKE_DIR/{name}" ]; then {later}; '
        f'else : > "$FAKE_DIR/{name}"; {first}; fi'
    )


_LIMITED = "echo 'HTTP 429: rate limit' >&2; exit 1"
_LIMITED_TIMED = "echo 'HTTP 429: rate limit; Retry-After: 100' >&2; exit 1"
_PATTERNS = {
    "listen": '"event listen"*',
    "url": '*"--jq .url"*',
    "view": '*"--json state,isDraft"*',
    "status": '*"--json headRefOid,baseRefOid,url,statusCheckRollup"*',
    "confirm": '*"--json headRefOid,baseRefOid,statusCheckRollup"*',
    "live": '*"--json headRefOid,baseRefOid"',
    "checks": '"pr checks"*',
    "graphql": '"api graphql"*',
    "limit": '"api rate_limit"*',
    "watch": '"run watch"*',
}


@dataclasses.dataclass(frozen=True)
class _Ran:
    """What one run printed, asked and wrote."""

    completed: subprocess.CompletedProcess[str]
    tmp_path: Path

    @property
    def out(self) -> str:
        """Return what the script printed."""
        return self.completed.stdout

    def asked(self, fragment: str) -> int:
        """Return how many recorded calls hold ``fragment``."""
        return sum(fragment in call for call in _calls(self.tmp_path))

    def files(self, pattern: str) -> str:
        """Return the content of every bundle file matching ``pattern``."""
        found = sorted((self.tmp_path / "bundle").glob(pattern))
        return "".join(path.read_text(encoding="utf-8") for path in found)

    def has(self, pattern: str) -> bool:
        """Report whether any bundle file matches ``pattern``."""
        return any((self.tmp_path / "bundle").glob(pattern))


def _stub_clock(tmp_path: Path) -> None:
    """Install a ``date`` whose ``+%s`` reads the scripted clock."""
    clock = tmp_path / "bin" / "date"
    clock.parent.mkdir(exist_ok=True)
    clock.write_text(
        "#!/bin/sh\n"
        '[ "$*" = "+%s" ] && exec cat "$FAKE_DIR/clock"\n'
        f'exec {shutil.which("date")} "$@"\n',
        encoding="utf-8",
    )
    clock.chmod(0o755)
    (tmp_path / "clock").write_text(f"{START}\n", encoding="utf-8")


def _wait(
    tmp_path: Path,
    script: str,
    *,
    files: dict[str, str] | None = None,
    deadline: int = END,
    timeout: int = 30,
    checkpoint: int = 60,
    **replies: str,
) -> _Ran:
    """Run one wait script, ``replies`` naming what ``gh`` does for each read."""
    defaults = {
        "listen": "sleep 0.3; echo 'Listening for events' >&2; exec sleep 1",
        "url": "echo https://github.com/octo/example/pull/124",
        "view": _view(),
        "status": _view(),
        "confirm": _view(),
        "live": _view(),
        "checks": _checks(),
        "graphql": f"echo {shlex.quote(_GRAPHQL)}",
        "limit": "exit 1",
        "watch": "echo watching",
    } | replies
    bundle = _bundle(tmp_path)
    for name, content in (files or {}).items():
        (bundle / name).write_text(content, encoding="utf-8")
    cases = "".join(
        f"  {pattern}) {defaults[kind]} ;;\n" for kind, pattern in _PATTERNS.items()
    )
    _fake_gh(tmp_path / "bin", f'case "$*" in\n{cases}esac\n')
    _stub_clock(tmp_path)
    arguments = [
        "--repo",
        "octo/example",
        "--pr",
        "124",
        "--bundle-dir",
        str(bundle),
        "--state-dir",
        str(bundle),
        "--deadline",
        str(deadline),
        "--reconcile-timeout",
        str(timeout),
        "--checkpoint",
        str(checkpoint),
        "--allowance",
        "900",
    ]
    if script == "scrutineer-watch-run":
        arguments += ["--run-id", "7"]
    else:
        arguments += ["--expected-head", "head1", "--expected-base", "base1"]
    completed = _run(SCRIPTS_DIR / script, arguments, _environment(tmp_path))
    assert completed.returncode == 0, outcome(tmp_path, completed)
    return _Ran(completed, tmp_path)


def _status(tmp_path: Path, **given: typ.Any) -> _Ran:  # noqa: ANN401
    """Run the status-only wait."""
    return _wait(tmp_path, "scrutineer-status-wait", **given)


def _stream(tmp_path: Path, **given: typ.Any) -> _Ran:  # noqa: ANN401
    """Run the stream wait."""
    return _wait(tmp_path, "scrutineer-stream-wait", **given)


def _watch(tmp_path: Path, **given: typ.Any) -> _Ran:  # noqa: ANN401
    """Run the bounded watcher."""
    return _wait(tmp_path, "scrutineer-watch-run", **given)


def _stopped(ran: _Ran, reason: str) -> None:
    """Require the wait to have stopped for ``reason``."""
    assert f"stop={reason}\n" in ran.out or f"stop_reason={reason}\n" in ran.out, (
        outcome(
            ran.tmp_path,
            ran.completed,
            f"expected {reason}: {ran.out}{ran.completed.stderr}",
        )
    )


_EXPECTED = {"expected-checks.txt": "CI\n"}
_PROVIDED = {"expected-checks.txt": "a::CI\n"}


# -- status-only wait -------------------------------------------------------- #


def test_a_block_found_in_the_gate_stops_the_status_wait(tmp_path: Path) -> None:
    """A standing block is reported as such, not slept through."""
    ran = _status(tmp_path, files={"status-check.blocked": ""})

    _stopped(ran, "blocked")
    assert "needs a reset" in ran.files("status-check.deferred"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


#: A read cap a fast double meets on a loaded machine, and a read well past it.
_CAP = 5
_PAST_CAP = "sleep 20"


@pytest.mark.parametrize(
    "slow",
    [{"status": f"{_PAST_CAP}; {_view()}"}, {"checks": f"{_PAST_CAP}; {_checks()}"}],
    ids=("status-read", "run-discovery"),
)
def test_each_status_read_is_capped(tmp_path: Path, slow: dict[str, str]) -> None:
    """A read longer than the reconcile timeout is an observation error."""
    ran = _status(tmp_path, timeout=_CAP, **slow)

    _stopped(ran, "observation-error")


def test_a_failed_status_read_stops_the_wait(tmp_path: Path) -> None:
    """A failure that is no rate limit is not retried."""
    ran = _status(tmp_path, status="echo 'HTTP 502' >&2; exit 1")

    _stopped(ran, "observation-error")
    assert ran.asked("pr view") == 1, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


@pytest.mark.parametrize(
    ("files", "given"),
    [
        ({}, {"status": _LIMITED}),
        (_PROVIDED, {"graphql": _LIMITED}),
        (_EXPECTED, {"checks": _LIMITED}),
        (_EXPECTED, {"confirm": _LIMITED}),
        (_PROVIDED, {"graphql": _nth(f"echo '{_GRAPHQL}'", _LIMITED, "asked")}),
    ],
    ids=(
        "status-read",
        "provider-read",
        "run-discovery",
        "confirming-read",
        "confirming-provider",
    ),
)
def test_a_limit_without_a_reset_blocks_the_status_wait(
    tmp_path: Path, files: dict[str, str], given: dict[str, str]
) -> None:
    """Wherever the limit is met, the wait stops as blocked."""
    ran = _status(tmp_path, files=files, **given)

    _stopped(ran, "blocked")
    assert ran.has("status-check.blocked"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


_SLOW_AT_THE_END = f"{_tick(END)}; {_PAST_CAP}; "


@pytest.mark.parametrize(
    "given",
    [
        {"checks": _checks(9), "live": _SLOW_AT_THE_END + _view()},
        {"confirm": _SLOW_AT_THE_END + _view()},
        {"live": _SLOW_AT_THE_END + _view()},
    ],
    ids=("new-run-identity", "confirming-read", "final-identity"),
)
def test_a_slow_identity_read_holds_the_status_wait(
    tmp_path: Path, given: dict[str, str]
) -> None:
    """Each later read is capped, so a slow one cannot end the wait as done."""
    ran = _status(tmp_path, files=_EXPECTED, timeout=_CAP, **given)

    _stopped(ran, "deadline")
    assert not ran.has("candidate-runs.txt"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_slow_confirming_read_is_read_again(tmp_path: Path) -> None:
    """The confirming read is capped; a timed-out one confirms nothing."""
    slow_once = _nth(f"{_PAST_CAP}; {_view()}", _view(), "confirmed")

    ran = _status(tmp_path, confirm=slow_once, timeout=_CAP, checkpoint=0)

    _stopped(ran, "terminal")
    assert ran.asked("url,statusCheckRollup") == 2, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_new_run_on_a_moved_head_supersedes(tmp_path: Path) -> None:
    """A run found after the head moved is not adopted."""
    ran = _status(tmp_path, checks=_checks(9), live=_view("head2"))

    _stopped(ran, "superseded")
    assert not ran.has("candidate-runs.txt"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_limited_identity_read_records_the_back_off(tmp_path: Path) -> None:
    """A limit on the new-run identity read is recorded, not dropped."""
    ran = _status(tmp_path, checks=_checks(9), live=f"{_tick(END)}; {_LIMITED_TIMED}")

    assert ran.files("status-check.backoff") == f"{END + 100}\n", outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_no_time_to_confirm_leaves_the_status_wait_open(tmp_path: Path) -> None:
    """With the budget spent after discovery, no confirming read starts."""
    ran = _status(tmp_path, checks=f"{_tick(END)}; {_checks()}")

    _stopped(ran, "deadline")
    assert ran.asked("--json headRefOid,baseRefOid,statusCheckRollup") == 0, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


# -- stream wait ------------------------------------------------------------- #


def test_no_time_left_for_the_url_read_starts_none(tmp_path: Path) -> None:
    """A recovery probe that uses the budget leaves no read to start."""
    ran = _stream(
        tmp_path,
        files={"status-check.recovery-due": "core\n0\n"},
        limit=f"{_tick(END)}; echo 1",
    )

    _stopped(ran, "deadline")
    assert ran.asked("--jq .url") == 0, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


#: The listener outlives a slow poll; the script stops it at the deadline.
_EVENT_AND_NOTICE = (
    "sleep 0.3; echo '{}'; echo 'Listening for events' >&2; exec sleep 20"
)


def test_no_time_for_the_checks_read_marks_it_timed_out(tmp_path: Path) -> None:
    """A view that spends the budget is followed by no checks read."""
    ran = _stream(tmp_path, view=f"{_tick(END)}; {_view()}")

    assert "checks=124" in ran.files("stream-call-*/reconcile-0.status"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    assert ran.asked("pr checks") == 0, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_checkpoint_past_the_deadline_reads_nothing(tmp_path: Path) -> None:
    """The second checkpoint of the same poll finds the call over."""
    ran = _stream(tmp_path, listen=_EVENT_AND_NOTICE, view=f"{_tick(END)}; {_view()}")

    assert ran.asked("state,isDraft") == 1, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    _stopped(ran, "deadline")


def test_a_limited_checks_read_records_the_back_off(tmp_path: Path) -> None:
    """A limit on ``gh pr checks`` is recorded like one on the view."""
    ran = _stream(tmp_path, checks=_LIMITED_TIMED)

    assert ran.files("status-check.backoff") == f"{START + 100}\n", outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_no_time_to_confirm_is_not_terminal(tmp_path: Path) -> None:
    """With the budget spent after the first reads, no confirming read starts."""
    ran = _stream(tmp_path, checks=f"{_tick(END)}; {_checks()}")

    assert ran.asked("--json headRefOid,baseRefOid,statusCheckRollup") == 0, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    assert "stop_reason=terminal" not in ran.out, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_failed_confirming_read_is_an_observation_error(tmp_path: Path) -> None:
    """A confirmation that could not be read is not a pending one."""
    ran = _stream(tmp_path, confirm="echo 'HTTP 502' >&2; exit 1")

    _stopped(ran, "observation-error")


def test_a_head_moved_at_confirmation_supersedes(tmp_path: Path) -> None:
    """The confirming read decides which candidate the checks belong to."""
    ran = _stream(tmp_path, confirm=_view("head2"))

    _stopped(ran, "superseded")


def test_a_check_missing_at_confirmation_keeps_the_wait_open(
    tmp_path: Path,
) -> None:
    """Every expected check must still be there when the wait ends."""
    other = _CHECK.replace('"name":"CI"', '"name":"other"')

    ran = _stream(tmp_path, files=_EXPECTED, confirm=_view(checks=other))

    assert "stop_reason=terminal" not in ran.out, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_limited_final_identity_read_is_recorded(tmp_path: Path) -> None:
    """A limit on the last read stops the wait and keeps the back-off."""
    ran = _stream(tmp_path, live=_LIMITED_TIMED)

    _stopped(ran, "observation-error")
    assert ran.files("status-check.backoff") == f"{START + 100}\n", outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_an_event_alone_runs_a_checkpoint(tmp_path: Path) -> None:
    """An event ends the wait at once, without waiting for the listener."""
    ran = _stream(tmp_path, listen="sleep 0.3; echo '{}'; sleep 20; exit 1")

    _stopped(ran, "terminal")


_HOLD = f'echo {END * 2} > "$FAKE_DIR/bundle/status-check.backoff"'


@pytest.mark.parametrize(
    ("listen", "checkpoint"),
    [
        (f"sleep 0.3; {_HOLD}; echo '{{}}'; sleep 10; exit 1", 60),
        (f"sleep 0.3; {_HOLD}; {_tick(START + 5)}; sleep 10; exit 1", 1),
    ],
    ids=("on-an-event", "on-the-interval"),
)
def test_a_shared_back_off_pauses_reconciliation(
    tmp_path: Path, listen: str, checkpoint: int
) -> None:
    """While another step holds the gate, the listener reads nothing."""
    ran = _stream(tmp_path, listen=listen, checkpoint=checkpoint)

    assert "paused" in ran.files("stream-call-*/reconcile.deferred"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    assert ran.asked("state,isDraft") == 0, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


# -- bounded watcher --------------------------------------------------------- #

_LATER = f"{_tick(START + 100)}; echo done"


def _second_refresh(then: str) -> str:
    """Return a ``pr checks`` that passes once and then runs ``then``."""
    return _nth(_checks(), then, "refreshed")


@pytest.mark.parametrize(
    ("reply", "kept", "message"),
    [
        (_LIMITED_TIMED, "status-check.backoff", False),
        (_LIMITED, "status-check.blocked", True),
    ],
    ids=("timed", "no-reset"),
)
def test_a_limit_on_the_refresh_after_a_watch_is_recorded(
    tmp_path: Path, reply: str, kept: str, *, message: bool
) -> None:
    """The second refresh records its limit, and says when nothing bounds it."""
    ran = _watch(tmp_path, watch=_LATER, checks=_second_refresh(reply))

    assert ran.has(kept), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    noted = "without a usable reset" in ran.files("status-check-*.error")
    assert noted == message, outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_refresh_deferred_after_a_watch_stays_due(tmp_path: Path) -> None:
    """A gate set during the watch leaves the refresh for the next call."""
    ran = _watch(tmp_path, watch=f"{_HOLD}; {_LATER}")

    assert ran.files("watch-call-*/status.refresh") == "deferred\n", outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    assert ran.has("status-check.due"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


def test_a_good_refresh_after_a_watch_is_no_longer_due(tmp_path: Path) -> None:
    """The second refresh moves the time of the last status read."""
    ran = _watch(tmp_path, watch=_LATER)

    assert ran.files("status-check.last") == f"{START + 100}\n", outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )
    assert not ran.has("status-check.due"), outcome(
        ran.tmp_path,
        ran.completed,
        ran.out,
    )


# -- check library ----------------------------------------------------------- #


def _library(tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a shell that has sourced the three libraries."""
    bundle = _bundle(tmp_path)
    sources = "".join(
        f". {shlex.quote(str(SCRIPTS_DIR / f'scrutineer-{name}'))}\n"
        for name in ("common", "rate-limit", "checks")
    )
    preamble = (
        f"set -euo pipefail\n{sources}cd {shlex.quote(str(bundle))}\n"
        "scrutineer_script=test bundle_dir=$PWD status_state_dir=$PWD\n"
        "repo=octo/example pr_number=124 expected_head=head1\n"
        f"reconcile_timeout_seconds=30 SCRUTINEER_NOW={START}\n"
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


def _status_of(tmp_path: Path, command: str) -> str:
    """Return the exit status of one library call and the provider result."""
    completed = _library(
        tmp_path,
        f"provider_result=none status=0\n{command} || status=$?\n"
        'echo "$status $provider_result"\n',
    )
    assert completed.returncode == 0, outcome(tmp_path, completed)
    return completed.stdout.strip()


def test_a_repository_may_name_its_host(tmp_path: Path) -> None:
    """``HOST/OWNER/REPO`` reads from that host."""
    completed = _library(
        tmp_path,
        'scrutineer_resolve_repository ghe.test/o/n\necho "$repo_host $repo_path"\n',
    )

    assert completed.stdout == "ghe.test o/n\n", outcome(tmp_path, completed)


def test_the_provider_read_is_capped_by_the_reconcile_timeout(
    tmp_path: Path,
) -> None:
    """A page slower than the cap is incomplete."""
    _fake_gh(tmp_path / "bin", f"sleep 3; echo '{_GRAPHQL}'\n")

    result = _status_of(
        tmp_path,
        "reconcile_timeout_seconds=1\n"
        f"fetch_provider_rollup_to octo/example head1 {END} .",
    )

    assert result == "1 incomplete", outcome(
        tmp_path,
        None,
        result,
    )


def test_a_spent_provider_deadline_asks_nothing(tmp_path: Path) -> None:
    """At the deadline no page is requested."""
    result = _status_of(
        tmp_path, f"fetch_provider_rollup_to octo/example head1 {START} ."
    )

    assert result == "1 incomplete", outcome(
        tmp_path,
        None,
        result,
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        None,
        "no page may be requested",
    )


def test_a_page_with_headers_is_read_from_its_body(tmp_path: Path) -> None:
    """``--include`` puts headers before the document."""
    reply = f"printf 'HTTP/2.0 200 OK\\r\\nX-A: b\\r\\n\\r\\n%s\\n' '{_GRAPHQL}'\n"
    _fake_gh(tmp_path / "bin", reply)

    result = _status_of(
        tmp_path, f"fetch_provider_rollup_to octo/example head1 {END} ."
    )

    assert result == "0 complete", outcome(
        tmp_path,
        None,
        result,
    )
    headers = (_bundle(tmp_path) / "provider-graphql.headers").read_text()
    assert "X-A: b" in headers, outcome(
        tmp_path,
        None,
        headers,
    )


def test_a_plain_entry_is_never_found_in_the_provider_rollup(
    tmp_path: Path,
) -> None:
    """Only ``PROVIDER::NAME`` entries are answered by the rollup."""
    (_bundle(tmp_path) / "provider.json").write_text('{"nodes":[]}\n')

    result = _status_of(tmp_path, "provider_entry_present CI provider.json")

    assert result == "1 none", outcome(
        tmp_path,
        None,
        result,
    )


def test_a_live_read_with_no_time_is_unread(tmp_path: Path) -> None:
    """No request is made and the identity is not judged."""
    result = _status_of(tmp_path, "fetch_live_candidate 0 live.json")

    assert result == "2 none", outcome(
        tmp_path,
        None,
        result,
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        None,
        "no read may start",
    )


def test_an_identity_without_both_ends_is_unread(tmp_path: Path) -> None:
    """A missing base is not a moved base."""
    (_bundle(tmp_path) / "live.json").write_text('{"headRefOid":"head1"}\n')

    result = _status_of(tmp_path, "live_candidate_matches live.json head1 base1")

    assert result == "2 none", outcome(
        tmp_path,
        None,
        result,
    )


def test_a_provider_snapshot_waits_for_the_gate(tmp_path: Path) -> None:
    """Under a back-off the snapshot is incomplete and asks nothing."""
    (_bundle(tmp_path) / "status-check.backoff").write_text(f"{END}\n")

    result = _status_of(tmp_path, f"provider_snapshot . {END}")

    assert result == "1 incomplete", outcome(
        tmp_path,
        None,
        result,
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        None,
        "no page may be requested",
    )


@pytest.mark.parametrize(
    ("status", "said"),
    [(1, "no time to probe"), (2, "back-off recorded"), (3, "blocked")],
)
def test_each_recovery_status_is_named(tmp_path: Path, status: int, said: str) -> None:
    """A caller reports what the recovery did and carries on."""
    completed = _library(tmp_path, f"report_rate_limit_recovery {status}\necho on\n")

    assert completed.stdout == "on\n", outcome(tmp_path, completed)
    assert said in completed.stderr, outcome(tmp_path, completed)
