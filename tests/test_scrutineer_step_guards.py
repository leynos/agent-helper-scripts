"""Guards of the run-scoped and pull-request ``scrutineer-*`` steps.

Each test drives one script into one guard: a shared back-off, a stale
deferral, a time bound, a rate limit seen on a read, a moved pull request or a
page that cannot be followed. Every ``gh`` here is a fake; nothing reaches
GitHub.
"""

from __future__ import annotations

import shutil
import time
import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from subagent_manifest import load_subagent_entry
from test_scrutineer_incomplete_reads import _HANG, _failed_run, _read, _step
from test_scrutineer_scripts import (
    _arguments,
    _bundle,
    _calls,
    _environment,
    _fake_gh,
    _review_threads,
    _run,
    _thread,
    _threads_page,
)

if typ.TYPE_CHECKING:
    import subprocess
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

_LIMITED = "echo 'HTTP 429: rate limit; Retry-After: 100' >&2; exit 1"
_RUN_VIEW = (
    """echo '{"headSha":"head1","event":"push","status":"completed","attempt":1}'"""
)
_PR_RUN_VIEW = """echo '{"headSha":"head1","event":"pull_request","attempt":1}'"""
_PR = ("--pr", "124", "--expected-base", "base1")
_PR_IDENTITY = (*_PR, "--expected-head", "head1")


def _exists(tmp_path: Path, name: str) -> bool:
    """Report whether the evidence bundle holds ``name``."""
    return (tmp_path / "bundle" / name).exists()


def _write(tmp_path: Path, name: str, content: str) -> None:
    """Put one file into the evidence bundle before a step runs."""
    (_bundle(tmp_path) / name).write_text(content, encoding="utf-8")


def _by_command(**replies: str) -> str:
    """Return a fake ``gh`` answering ``run view``, ``pr view`` and ``api``."""
    cases = "".join(
        f'"{key.replace("_", " ")}"*) {reply} ;;\n' for key, reply in replies.items()
    )
    return f'case "$*" in\n{cases}esac\n'


def _assert_backed_off(tmp_path: Path) -> None:
    """Require the shared state to hold the rate limit that was just seen."""
    assert int(_read(tmp_path, "status-check.backoff")) > time.time() + 50, outcome(
        tmp_path,
        None,
        "the shared back-off must run more than 50 seconds past now",
    )


@pytest.mark.parametrize(
    ("name", "body", "extra"),
    [
        (
            "scrutineer-resolve-pr-runs",
            _by_command(pr_view="echo '{}'", pr_checks=_LIMITED),
            (),
        ),
        ("scrutineer-resolve-commit-runs", _LIMITED, ()),
        ("scrutineer-verify-run", _LIMITED, ()),
        (
            "scrutineer-verify-run",
            _by_command(run_view=_PR_RUN_VIEW, pr_view=_LIMITED),
            _PR,
        ),
        (
            "scrutineer-recheck-attempt",
            _by_command(run_view="echo '{\"attempt\":1}'", pr_view=_LIMITED),
            _PR_IDENTITY,
        ),
        ("scrutineer-snapshot-attempt", _LIMITED, ()),
        ("scrutineer-failed-log", _LIMITED, ()),
    ],
    ids=(
        "pr-checks",
        "run-list",
        "candidate",
        "verification-base",
        "recheck-base",
        "snapshot",
        "failed-log",
    ),
)
def test_a_rate_limited_read_is_recorded_for_every_step(
    tmp_path: Path, name: str, body: str, extra: tuple[str, ...]
) -> None:
    """The limit reaches the shared state, so the next step waits."""
    _failed_run(tmp_path)
    completed = _step(tmp_path, name, body, *extra)

    assert completed.returncode == 0, outcome(tmp_path, completed)
    _assert_backed_off(tmp_path)


@pytest.mark.parametrize(
    ("name", "marker"),
    [
        ("scrutineer-resolve-commit-runs", "resolution.deferred"),
        ("scrutineer-recheck-attempt", "recheck.deferred"),
        ("scrutineer-snapshot-attempt", "view.deferred"),
    ],
)
def test_a_shared_back_off_defers_the_read(
    tmp_path: Path, name: str, marker: str
) -> None:
    """While another step is backing off nothing is requested."""
    _write(tmp_path, "status-check.backoff", f"{int(time.time()) + 600}\n")
    completed = _step(tmp_path, name, "exit 1\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert _exists(tmp_path, marker), outcome(
        tmp_path,
        completed,
        f"a shared back-off must defer the read and leave the {marker} marker",
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        "a shared back-off must defer the read without calling gh",
    )


@pytest.mark.parametrize(
    "name",
    [
        "scrutineer-recheck-attempt",
        "scrutineer-snapshot-attempt",
        "scrutineer-failed-log",
    ],
)
def test_a_lapsed_deferral_does_not_hold_the_read(tmp_path: Path, name: str) -> None:
    """A note left by a back-off that is over is cleared."""
    _failed_run(tmp_path)
    _write(tmp_path, "status-check.deferred", "backoff until 1\n")
    completed = _step(tmp_path, name, "echo '{\"attempt\":1}'\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert not _exists(tmp_path, "status-check.deferred"), outcome(
        tmp_path,
        completed,
        "a lapsed deferral must not hold the read: status-check.deferred must be gone",
    )
    assert len(_calls(tmp_path)) == 1, outcome(
        tmp_path,
        completed,
        "a lapsed deferral must let the read run exactly once",
    )


@pytest.mark.parametrize(
    ("name", "output"),
    [
        ("scrutineer-recheck-attempt", "recheck_status=124\n"),
        ("scrutineer-snapshot-attempt", "view_status=124\n"),
    ],
)
def test_the_reconcile_timeout_caps_a_read_under_a_distant_deadline(
    tmp_path: Path, name: str, output: str
) -> None:
    """The time left to the call does not widen one read."""
    started = time.monotonic()
    completed = _step(
        tmp_path,
        name,
        _HANG,
        "--deadline",
        "4102444800",
        "--reconcile-timeout",
        "1",
    )

    assert completed.stdout.startswith(output), outcome(tmp_path, completed)
    assert time.monotonic() - started < 20, outcome(
        tmp_path,
        completed,
        "the reconcile timeout must bound the read under a distant deadline",
    )


@pytest.mark.parametrize(
    ("view", "marker", "text"),
    [
        (
            'echo \'{"headRefOid":"head1","baseRefOid":"base2"}\'',
            "attempt.superseded",
            "live head1/base2",
        ),
        (
            'echo \'{"headRefOid":"head2","baseRefOid":"base1"}\'',
            "attempt.superseded",
            "live head2/base1",
        ),
        ("echo 'HTTP 502' >&2; exit 1", "verification.incomplete", "exit=1"),
    ],
    ids=("base-moved", "head-moved", "base-unread"),
)
def test_a_recheck_compares_the_live_pull_request(
    tmp_path: Path, view: str, marker: str, text: str
) -> None:
    """A moved or unreadable identity is recorded."""
    body = _by_command(run_view="echo '{\"attempt\":1}'", pr_view=view)
    completed = _step(tmp_path, "scrutineer-recheck-attempt", body, *_PR_IDENTITY)

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert text in _read(tmp_path, marker), outcome(
        tmp_path,
        completed,
        f"the recheck must record {text!r} in {marker}",
    )


def test_a_snapshot_without_a_watch_call_is_written_to_the_bundle(
    tmp_path: Path,
) -> None:
    """A run that was never watched can still be snapshotted."""
    completed = _step(tmp_path, "scrutineer-snapshot-attempt", _RUN_VIEW + "\n")

    assert completed.stdout.startswith("view_status=0\n"), outcome(tmp_path, completed)
    assert "head1" in _read(tmp_path, "run.json"), outcome(
        tmp_path,
        completed,
        "a snapshot without a watch call must be written to run.json",
    )
    assert _exists(tmp_path, "view.stderr"), outcome(
        tmp_path,
        completed,
        "a snapshot without a watch call must keep the view's stderr",
    )


@pytest.mark.parametrize("named", [True, False], ids=("option", "watch-latest"))
def test_a_snapshot_is_filed_with_its_watch_call(tmp_path: Path, named: bool) -> None:
    """The call directory and its deadline come from the option or the bundle."""
    call = _bundle(tmp_path) / "watch-call-1"
    call.mkdir()
    (call / "call.deadline").write_text("4102444800\n")
    extra = ("--watch-call", str(call)) if named else ()
    if not named:
        _write(tmp_path, "watch-latest", f"{call}\n")
    body = "echo note >&2; " + _RUN_VIEW + "\n"

    completed = _step(tmp_path, "scrutineer-snapshot-attempt", body, *extra)

    assert completed.stdout.startswith("view_status=0\n"), outcome(tmp_path, completed)
    assert "head1" in (call / "run.json").read_text(), outcome(
        tmp_path,
        completed,
        "a snapshot must be filed in its watch call's directory",
    )
    assert "head1" in _read(tmp_path, "run.json"), outcome(
        tmp_path,
        completed,
        "a snapshot must also be written to the bundle's run.json",
    )
    assert _read(tmp_path, "view.stderr") == "note\n", outcome(
        tmp_path,
        completed,
        "the view's stderr note must be kept verbatim",
    )


def test_the_watch_calls_deadline_bounds_the_later_steps(tmp_path: Path) -> None:
    """A deadline recorded by the watch is honoured without an option."""
    _failed_run(tmp_path)
    call = tmp_path / "bundle" / "watch-call-1"
    call.mkdir()
    (call / "call.deadline").write_text("1\n")
    _write(tmp_path, "watch-latest", f"{call}\n")

    completed = _step(tmp_path, "scrutineer-failed-log", "echo log\n")

    assert completed.stdout == "logs_status=124\n", outcome(tmp_path, completed)
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        "the watch call's deadline must stop the later steps from calling gh",
    )


def test_a_failed_snapshot_is_marked_and_omits_the_log(tmp_path: Path) -> None:
    """An old run state must not choose whether to fetch a log."""
    _failed_run(tmp_path)
    _step(tmp_path, "scrutineer-snapshot-attempt", "exit 1\n")
    assert _exists(tmp_path, "run.snapshot.failed"), outcome(
        tmp_path,
        None,
        "a failed snapshot must leave a run.snapshot.failed marker",
    )
    before = len(_calls(tmp_path))

    completed = _step(tmp_path, "scrutineer-failed-log", "echo log\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "no current snapshot" in _read(tmp_path, "failed-log.omitted"), outcome(
        tmp_path,
        completed,
        "a failed snapshot must omit the log and say there is no current snapshot",
    )
    assert len(_calls(tmp_path)) == before, outcome(
        tmp_path,
        completed,
        "a failed snapshot must make no log download call",
    )


@pytest.mark.parametrize(
    "event",
    [_RUN_VIEW, _PR_RUN_VIEW],
    ids=("push", "pull-request"),
)
def test_a_back_off_begun_meanwhile_defers_the_run_base(
    tmp_path: Path, event: str
) -> None:
    """A verdict without its run-bound base stays unverified."""
    gate = 'echo 4102444800 > "$FAKE_DIR/bundle/status-check.backoff"; '
    body = _by_command(
        run_view=event,
        pr_view=gate + """echo '{"baseRefOid":"base1"}'""",
    )
    completed = _step(tmp_path, "scrutineer-verify-run", body, *_PR)

    assert completed.stdout == "candidate_state=base-unverified\n", outcome(
        tmp_path, completed
    )
    assert "deferred" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "a back-off begun during the run must mark the verification deferred",
    )
    assert not any(call.startswith("api repos/") for call in _calls(tmp_path)), outcome(
        tmp_path,
        completed,
        "a back-off begun during the run must stop the run-base read",
    )


def test_the_run_base_is_read_from_the_repository_host(tmp_path: Path) -> None:
    """A ``HOST/OWNER/REPO`` repository asks its own host."""
    body = _by_command(
        run_view=_RUN_VIEW,
        pr_view="""echo '{"baseRefOid":"base1"}'""",
        api="""echo '{"pull_requests":[{"number":124,"base":{"sha":"base1"}}]}'""",
    )
    completed = _step(
        tmp_path,
        "scrutineer-verify-run",
        body,
        *_PR,
        "--repo",
        "ghe.example/octo/example",
    )

    assert completed.stdout == "candidate_state=verified\n", outcome(
        tmp_path, completed
    )
    assert any(
        call.startswith("api repos/octo/example/actions/runs/7 --hostname ghe.example")
        for call in _calls(tmp_path)
    ), outcome(
        tmp_path,
        completed,
        "the run base must be read from the repository host ghe.example",
    )


def test_an_attempt_directory_that_cannot_be_made_is_an_error(
    tmp_path: Path,
) -> None:
    """A name that neither exists nor can be created stops the script."""
    root = _bundle(tmp_path)
    (root / "run-7-attempt-1").symlink_to(root / "missing" / "target")
    _fake_gh(tmp_path / "bin", _RUN_VIEW + "\n")
    arguments = _arguments("scrutineer-verify-run", root)
    index = arguments.index("--bundle-dir")
    arguments[index] = "--attempt-root"

    completed = _run(
        SCRIPTS_DIR / "scrutineer-verify-run", arguments, _environment(tmp_path)
    )

    assert completed.returncode == 1, outcome(tmp_path, completed)
    assert "cannot create" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"an attempt directory that cannot be made must be reported: {completed.stderr}",
    )


def test_a_check_listing_with_an_unknown_status_is_not_resolved(
    tmp_path: Path,
) -> None:
    """Rows from a status ``gh pr checks`` does not use are not an answer."""
    row = "printf 'ci\\tpass\\t1m\\thttps://github.com/o/r/actions/runs/7\\t\\n'"
    body = _by_command(pr_view="echo '{}'", pr_checks=f"{row}; exit 4")

    completed = _step(tmp_path, "scrutineer-resolve-pr-runs", body)

    assert completed.stdout == "resolution=incomplete\n", outcome(tmp_path, completed)
    assert not _exists(tmp_path, "candidate-runs.txt"), outcome(
        tmp_path,
        completed,
        "a check listing with an unknown status must not be recorded as candidate runs",
    )


def test_a_listing_that_reports_no_checks_names_none(tmp_path: Path) -> None:
    """Anything else on standard output is not a check."""
    body = _by_command(
        pr_view="echo '{}'",
        pr_checks="echo header; echo 'no checks reported' >&2; exit 1",
    )

    completed = _step(tmp_path, "scrutineer-resolve-pr-runs", body)

    assert completed.stdout == "resolution=done\n", outcome(tmp_path, completed)
    assert _read(tmp_path, "non-actions-checks.txt") == "", outcome(
        tmp_path,
        completed,
        "a listing that reports no checks must record an empty non-Actions list",
    )


def _threads(tmp_path: Path, reply: str) -> subprocess.CompletedProcess[str]:
    """Collect review threads from a ``gh`` that always gives ``reply``."""
    return _step(tmp_path, "scrutineer-review-threads", f"echo '{reply}'\n")


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        ('{"errors":[{"message":"boom"}]}', 5),
        ('{"errors":[{"type":"RATE_LIMITED"}]}', 4),
    ],
    ids=("error", "rate-limit"),
)
def test_a_graphql_error_reply_is_not_a_collection(
    tmp_path: Path, reply: str, status: int
) -> None:
    """``gh`` can succeed and still carry the failure in the reply."""
    completed = _threads(tmp_path, reply)

    assert completed.returncode == status, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )


def test_a_page_that_does_not_say_if_it_is_the_last_is_incomplete(
    tmp_path: Path,
) -> None:
    """``hasNextPage`` must be a boolean."""
    completed = _threads(
        tmp_path,
        '{"data":{"repository":{"pullRequest":{"reviewThreads":'
        '{"nodes":[],"pageInfo":{"hasNextPage":"yes","endCursor":"c1"}}}}}}',
    )

    assert completed.returncode == 5, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    requests = [line for line in _calls(tmp_path) if line.startswith("api graphql")]
    assert len(requests) == 1, outcome(
        tmp_path,
        completed,
        "an unreadable page must not be followed",
    )


def test_review_threads_are_read_from_the_repository_host(tmp_path: Path) -> None:
    """A ``HOST/OWNER/REPO`` repository asks its own host."""
    _review_threads(
        tmp_path, {"first": _threads_page(_thread("T1", "true", 1, ""), "")}
    )
    completed = _run(
        SCRIPTS_DIR / "scrutineer-review-threads",
        [
            "--repo",
            "ghe.example/octo/example",
            "--pr",
            "124",
            "--bundle-dir",
            str(_bundle(tmp_path)),
        ],
        _environment(tmp_path),
    )

    assert completed.returncode == 0, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    last = [line for line in _calls(tmp_path) if "--hostname" in line][-1]
    assert "--hostname ghe.example " in last, outcome(
        tmp_path,
        completed,
        f"review threads must be read from the repository host: {last!r}",
    )


def test_a_script_refuses_an_option_it_does_not_take(tmp_path: Path) -> None:
    """A name that another script takes is still unknown here."""
    completed = _step(
        tmp_path, "scrutineer-resolve-commit-runs", "exit 1\n", "--pr", "1"
    )

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert "unknown option: --pr" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a script must refuse an option it does not take: {completed.stderr}",
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        "a refused option must make no gh call",
    )


@pytest.mark.parametrize(
    ("second", "gate", "token"),
    [
        (_RUN_VIEW, False, "current"),
        ("""echo '{"headSha":"head1"}'""", False, "incomplete"),
        ("echo 'HTTP 502' >&2; exit 1", False, "incomplete"),
        (_RUN_VIEW, True, "deferred"),
    ],
    ids=("usable", "unusable-reply", "failed-read", "deferred"),
)
def test_a_snapshot_says_whether_run_json_is_this_read(
    tmp_path: Path, second: str, gate: bool, token: str
) -> None:
    """An earlier ``run.json`` is never presented as the current snapshot."""
    first = _step(tmp_path, "scrutineer-snapshot-attempt", _RUN_VIEW + "\n")
    assert "\nsnapshot=current\n" in first.stdout, outcome(tmp_path, first)
    earlier = _read(tmp_path, "run.json")
    if gate:
        _write(tmp_path, "status-check.backoff", f"{int(time.time()) + 600}\n")

    completed = _step(tmp_path, "scrutineer-snapshot-attempt", second + "\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert f"\nsnapshot={token}\n" in completed.stdout, outcome(
        tmp_path,
        completed,
        f"the snapshot state must be reported as snapshot={token}: {completed.stdout}",
    )
    assert _exists(tmp_path, "run.snapshot.failed") == (token == "incomplete"), outcome(
        tmp_path,
        completed,
        "run.snapshot.failed must exist only for an incomplete snapshot: "
        f"token={token!r}",
    )
    assert _exists(tmp_path, "view.deferred") == (token == "deferred"), outcome(
        tmp_path,
        completed,
        f"view.deferred must exist only for a deferred snapshot: token={token!r}",
    )
    assert _read(tmp_path, "run.json") == earlier, outcome(
        tmp_path,
        completed,
        "run.json must keep its earlier content unless the snapshot is current: "
        f"token={token!r}",
    )


def test_the_instructions_use_only_a_current_snapshot() -> None:
    """The agent is told which token makes ``run.json`` usable."""
    instructions = " ".join(
        str(load_subagent_entry("scrutineer")["instructions"]).split()
    )

    assert "Use `run.json` only when `snapshot=current`" in instructions, (
        "the instructions must allow run.json only for a current snapshot"
    )
    assert (
        "Take the verdict from a `snapshot=current` attempt snapshot" in instructions
    ), "the instructions must take the verdict only from a current attempt snapshot"


_FAILED_VIEW = (
    """echo '{"headSha":"head1","status":"completed",'"""
    """'"conclusion":"failure","attempt":1}'"""
)


@pytest.mark.parametrize("later", ["deferred", "interrupted", "unrun"])
def test_the_log_step_uses_only_a_current_snapshot(tmp_path: Path, later: str) -> None:
    """A back-off that ends between the steps does not revive an old run.json."""
    _step(tmp_path, "scrutineer-snapshot-attempt", _FAILED_VIEW + "\n")
    assert _read(tmp_path, "snapshot.state") == "current\n", outcome(
        tmp_path,
        None,
        "a current snapshot must be recorded as current",
    )
    if later == "deferred":
        _write(tmp_path, "status-check.backoff", f"{int(time.time()) + 600}\n")
        _step(tmp_path, "scrutineer-snapshot-attempt", _FAILED_VIEW + "\n")
        _write(tmp_path, "status-check.backoff", "1\n")
    elif later == "interrupted":
        killer = 'kill -KILL "$(ps -o ppid= -p $PPID | tr -d " ")"; sleep 5\n'
        _step(tmp_path, "scrutineer-snapshot-attempt", killer)
    else:
        (tmp_path / "bundle" / "snapshot.state").unlink()
    before = len(_calls(tmp_path))

    completed = _step(tmp_path, "scrutineer-failed-log", "echo log\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "no current snapshot" in _read(tmp_path, "failed-log.omitted"), outcome(
        tmp_path,
        completed,
        "the log step must omit the log when there is no current snapshot",
    )
    assert len(_calls(tmp_path)) == before, outcome(
        tmp_path,
        completed,
        "the log step must make no download call without a current snapshot",
    )


@pytest.mark.parametrize("name", ["scrutineer-snapshot-attempt"])
def test_a_snapshot_without_jq_is_a_missing_command(tmp_path: Path, name: str) -> None:
    """A successful read must not be reported as an unusable reply."""
    tools = tmp_path / "tools"
    tools.mkdir()
    _fake_gh(tmp_path / "bin", _RUN_VIEW + "\n")
    for tool in ("bash", "env", "dirname", "cat", "timeout", "rm", "mv", "cp"):
        (tools / tool).symlink_to(shutil.which(tool))
    (tools / "gh").symlink_to(tmp_path / "bin" / "gh")

    completed = _run(
        SCRIPTS_DIR / name,
        _arguments(name, _bundle(tmp_path)),
        _environment(tmp_path, path=str(tools)),
    )

    assert completed.returncode == 3, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert "required command not found: jq" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a missing jq must be reported as a missing command: {completed.stderr}",
    )


def test_a_snapshot_missing_a_command_is_not_current(tmp_path: Path) -> None:
    """The state is rewritten before the command check, with builtins only."""
    _step(tmp_path, "scrutineer-snapshot-attempt", _FAILED_VIEW + "\n")
    assert _read(tmp_path, "snapshot.state") == "current\n", outcome(
        tmp_path,
        None,
        "the state must be rewritten as current before the command check runs",
    )
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in ("bash", "env", "dirname", "cat", "timeout", "rm", "cp", "jq"):
        (tools / tool).symlink_to(shutil.which(tool))
    for tool in ("grep", "head", "sed", "date"):
        (tools / tool).symlink_to(shutil.which(tool))
    (tools / "gh").symlink_to(tmp_path / "bin" / "gh")
    name = "scrutineer-snapshot-attempt"

    completed = _run(
        SCRIPTS_DIR / name,
        _arguments(name, _bundle(tmp_path)),
        _environment(tmp_path, path=str(tools)),
    )
    assert completed.returncode == 3, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert "required command not found: mv" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a missing mv must be reported as a missing command: {completed.stderr}",
    )
    before = len(_calls(tmp_path))
    log = _step(tmp_path, "scrutineer-failed-log", "echo log\n")

    assert log.returncode == 0, outcome(tmp_path, log)
    assert "no current snapshot" in _read(tmp_path, "failed-log.omitted"), outcome(
        tmp_path,
        log,
        "a snapshot missing a command must omit the log without a current snapshot",
    )
    assert len(_calls(tmp_path)) == before, outcome(
        tmp_path,
        log,
        "a snapshot missing a command must make no download call",
    )


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("scrutineer-snapshot-attempt", "run.json"),
        ("scrutineer-recheck-attempt", "recheck.json"),
    ],
)
def test_a_read_without_a_deadline_gets_the_read_timeout(
    tmp_path: Path, name: str, kept: str
) -> None:
    """With no deadline given or recorded, a slow reply is not cut to 1 s."""
    completed = _step(tmp_path, name, "sleep 2\n" + _FAILED_VIEW + "\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "head1" in _read(tmp_path, kept), outcome(tmp_path, completed)
