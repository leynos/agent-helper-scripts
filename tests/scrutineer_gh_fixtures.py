"""Canned `gh` output and the settings that select it, for the Scrutineer tests.

The data is shaped after genuine `gh` output; `scrutineer_gh_double` replays it.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    from collections.abc import Sequence

# Real `gh pr checks` output is `name<TAB>status<TAB>elapsed<TAB>url<TAB>desc`.
# Actions links carry `/actions/runs/<run>/job/<job>`; app checks carry a
# foreign host, and some report no URL at all. Every column below is shaped
# after genuine output from this repository's own pull request.
PR_CHECKS_TSV = (
    "Makefile gates\tpass\t1m11s\t"
    "https://github.com/octo/example/actions/runs/34537499940/job/103072412483\t\n"
    "Kody Code Review\tskipping\t1s\thttps://kodus.io\t\n"
    "Sourcery review\tskipping\t0\thttps://sourcery.ai\t\n"
    "automerge\tskipping\t0\t"
    "https://github.com/octo/example/actions/runs/34537498828/job/103072409707\t\n"
    "CodeRabbit\tpass\t0\t\tReview completed\n"
)
# The same run appears once per job; a second job of run 34537499940 proves the
# deduplication requirement rather than assuming it.
PR_CHECKS_TSV_DUPLICATED = PR_CHECKS_TSV + (
    "Makefile gates (rerun)\tpass\t1m02s\t"
    "https://github.com/octo/example/actions/runs/34537499940/job/103072412999\t\n"
)

ACTIONS_RUN_IDS = ("34537498828", "34537499940")
NON_ACTIONS_CHECKS = ("Kody Code Review", "Sourcery review", "CodeRabbit")
CHECK_SUITE_EVENT = "com.github.pull_request.check_suite.status.changed.v1"
#: One CloudEvent line shaped after `gh event listen` stdout.
STREAM_EVENT = (
    '{"id":"evt-1","type":"com.github.pull_request.check_suite.status.changed.v1",'
    '"data":{"conclusion":"success","api_url":"https://api.github.com/repos/'
    'octo/example/check-suites/1"}}\n'
)
TERMINAL_ROLLUP: tuple[dict[str, object], ...] = (
    {
        "__typename": "CheckRun",
        "name": "Makefile gates",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "workflowName": "CI",
    },
)
PENDING_ROLLUP: tuple[dict[str, object], ...] = (
    {
        "__typename": "CheckRun",
        "name": "Makefile gates",
        "status": "IN_PROGRESS",
        "conclusion": "",
        "workflowName": "CI",
    },
)


# Real `--log-failed` output is tab separated as `job\tstep\ttimestamp message`,
# and GitHub frequently attributes lines to `UNKNOWN STEP` rather than a real
# step. The instructions warn against trusting that attribution, so the double
# reproduces it rather than an idealized log.
FAILED_STEP_LOG = (
    "Makefile gates\tUNKNOWN STEP\t2026-09-10T14:17:31.5101381Z "
    "Current runner version: '2.337.0'\n"
    "Makefile gates\tRun CI gate sequence\t2026-09-10T14:18:09.8112340Z "
    "E   assert 1 == 2\n"
)
LOG_RETRIEVAL_ERROR = "failed to get run log: log expired for this attempt (HTTP 410)\n"


@dc.dataclass(frozen=True)
class StreamOptions:
    """Canned Event Streams listener behaviour.

    Attributes
    ----------
    event_exit : int
        Exit status of the listener.
    event_delay : float
        Seconds the listener sleeps before answering. Ignored when
        ``handshake_after_pending`` is set.
    handshake_after_pending : bool
        When true, the listener waits up to 10 seconds for a pending rollup read
        before it exits.
    event_notices : sequence of str or None
        Lines written to stderr. None writes ``Listening for events.``.
    event_events : sequence of str or None
        Lines written to stdout. None writes the recorded check-suite event.
    event_marker : str
        File name, in the bundle directory, that is touched when the listener starts.
    """

    event_exit: int = 0
    event_delay: float = 0.0
    handshake_after_pending: bool = False
    event_notices: Sequence[str] | None = None
    event_events: Sequence[str] | None = None
    event_marker: str = "event-listener.marker"


@dc.dataclass(frozen=True)
class RateLimitOptions:
    """Canned rate-limit responses.

    Attributes
    ----------
    rate_limit_reset : int or None
        Reset time returned by the rate-limit quota read. None reads as 0.
    pr_view_rate_limit_after : int or None
        Once more than this many ``gh pr view`` calls have been made, each later call
        returns HTTP 429. None never limits.
    graphql_rate_limit_calls : tuple of int
        1-based numbers of the GraphQL calls that return HTTP 429.
    run_base_rate_limit : bool
        When true, the workflow-run metadata read returns HTTP 429.
    """

    rate_limit_reset: int | None = None
    pr_view_rate_limit_after: int | None = None
    graphql_rate_limit_calls: tuple[int, ...] = ()
    run_base_rate_limit: bool = False


@dc.dataclass(frozen=True)
class RunAttemptOptions:
    """Canned run, attempt and watcher responses.

    Attributes
    ----------
    run_list : sequence of dict or None
        Runs returned by ``gh run list``. None returns one successful run for each
        of ``ACTIONS_RUN_IDS``.
    candidate : dict or None
        Run returned by ``gh run view --json``. None returns the default failed run.
    latest_attempt : str or None
        Attempt number reported when ``attempt`` is requested. None keeps the
        assigned attempt.
    watch_exit : int
        Exit status of ``gh run watch``.
    watch_delay : float
        Seconds ``gh run watch`` sleeps before it exits.
    watch_stderr : str
        Text written to stderr by ``gh run watch``.
    watcher_marker : str
        File name, in the bundle directory, that is touched when the watch starts.
    logs_exit : int
        Exit status of ``gh run view --log-failed``. A non-zero status returns the
        log-retrieval error text.
    """

    run_list: Sequence[dict[str, object]] | None = None
    candidate: dict[str, object] | None = None
    latest_attempt: str | None = None
    watch_exit: int = 0
    watch_delay: float = 0.0
    watch_stderr: str = ""
    watcher_marker: str = "watcher-started.marker"
    logs_exit: int = 0


@dc.dataclass(frozen=True)
class FallbackOptions:
    """Canned PR-check and rollup responses for the fallback.

    Attributes
    ----------
    pr_checks : str
        Output of ``gh pr checks`` when no other output is set.
    pr_checks_sequence : list of str or None
        Successive ``gh pr checks`` outputs, one per call. The last one repeats.
    pr_checks_delay : float
        Seconds ``gh pr checks`` sleeps before it answers.
    pr_checks_exit : int
        Exit status of ``gh pr checks``.
    pr_checks_stderr : str
        Text written to stderr by ``gh pr checks``.
    pr_checks_output : str or None
        Fixed ``gh pr checks`` output. When not None it replaces the sequence.
    status_check_rollup : sequence of dict
        Status check rollup in the ``gh pr view`` JSON when no sequence is set.
    status_check_rollup_sequence : list of list of dict or None
        Successive rollups, one per ``gh pr view`` call. The last one repeats.
    pr_view_head_sequence : list of str or None
        Successive ``headRefOid`` values for ``gh pr view``. None uses the assigned
        commit.
    pr_view_exit : int
        Exit status of ``gh pr view`` when no exit sequence is set.
    pr_view_stderr : str
        Text written to stderr by a failing ``gh pr view``.
    pr_view_delay : float
        Seconds ``gh pr view`` sleeps before it answers.
    pr_view_base : str or None
        ``baseRefOid`` reported by ``gh pr view``. None uses the assigned base commit.
    pr_view_exit_sequence : list of int or None
        Successive exit statuses for ``gh pr view``. The last one repeats.
    pr_view_omit_base_after : int or None
        After this many ``gh pr view`` calls, ``baseRefOid`` is left out of the JSON.
    recheck_exit : int
        Exit status of the recheck read, which asks for ``attempt``, ``status``,
        ``conclusion`` and ``headSha``.
    recheck_stderr : str
        Text written to stderr when ``recheck_exit`` is non-zero.
    graphql_rollup : sequence of dict or None
        Nodes of the provider rollup GraphQL response. None gives an empty list.
    run_base : str or None
        Base commit returned by the workflow-run metadata read. None uses the
        assigned base commit.
    """

    pr_checks: str = PR_CHECKS_TSV
    pr_checks_sequence: list[str] | None = None
    pr_checks_delay: float = 0.0
    pr_checks_exit: int = 8
    pr_checks_stderr: str = ""
    pr_checks_output: str | None = None
    status_check_rollup: Sequence[dict[str, object]] = TERMINAL_ROLLUP
    status_check_rollup_sequence: list[list[dict[str, object]]] | None = None
    pr_view_head_sequence: list[str] | None = None
    pr_view_exit: int = 0
    pr_view_stderr: str = ""
    pr_view_delay: float = 0.0
    pr_view_base: str | None = None
    pr_view_exit_sequence: list[int] | None = None
    pr_view_omit_base_after: int | None = None
    recheck_exit: int = 0
    recheck_stderr: str = ""
    graphql_rollup: Sequence[dict[str, object]] | None = None
    run_base: str | None = None


@dc.dataclass(frozen=True, init=False)
class GhDoubleOptions:
    """Grouped canned responses and failure settings for the doubled gh.

    Parameters
    ----------
    **kwargs : object
        Flat field names from the four option groups: ``stream``, ``rate_limit``,
        ``run_attempt`` and ``fallback``. Grouped option objects are not accepted, so
        ``stream=StreamOptions(...)`` raises ``TypeError``.

    Attributes
    ----------
    stream : StreamOptions
        Event Streams listener settings, built from the matching flat names.
    rate_limit : RateLimitOptions
        Rate-limit settings, built from the matching flat names.
    run_attempt : RunAttemptOptions
        Run, attempt and watcher settings, built from the matching flat names.
    fallback : FallbackOptions
        PR-check, rollup and status settings, built from the matching flat names.

    Raises
    ------
    TypeError
        If a keyword is not a field of any of the four option groups.
    """

    stream: StreamOptions
    rate_limit: RateLimitOptions
    run_attempt: RunAttemptOptions
    fallback: FallbackOptions

    def __init__(self, **kwargs: object) -> None:
        """Build the grouped options from flat keyword arguments."""
        groups = {
            "stream": StreamOptions,
            "rate_limit": RateLimitOptions,
            "run_attempt": RunAttemptOptions,
            "fallback": FallbackOptions,
        }
        for attribute, group in groups.items():
            names = {field.name for field in dc.fields(group)}
            values = {key: kwargs.pop(key) for key in names & kwargs.keys()}
            object.__setattr__(self, attribute, group(**values))
        if kwargs:
            raise TypeError(f"unknown GhDoubleOptions field: {next(iter(kwargs))}")


@dc.dataclass(frozen=True)
class Assignment:
    """The candidate identity a procedure run is expected to address.

    Attributes
    ----------
    repo : str
        Repository the run belongs to, as ``OWNER/REPO``.
    pr_number : str
        Number of the pull request.
    run_id : str
        Actions run ID.
    attempt : str
        Attempt number of the run.
    expected_sha : str
        Commit SHA the run must address.
    base_ref : str
        Base branch name of the pull request.
    base_oid : str
        Base commit SHA of the pull request.
    """

    repo: str = "octo/example"
    pr_number: str = "124"
    run_id: str = "34537499940"
    attempt: str = "2"
    expected_sha: str = "9769ee4b0f51ca8a96531357920cedff54dcc6ee"
    base_ref: str = "main"
    base_oid: str = "b47e6a1c9d2f3e4a5b6c7d8e9f0a1b2c3d4e5f60"
