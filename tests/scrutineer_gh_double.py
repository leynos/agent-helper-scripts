"""An argument-validating `gh` double for the Scrutineer tests.

The double is deliberately strict. It validates the repository, run ID, attempt,
commit SHA, PR number, and the flags each subcommand must carry, and records a
violation for anything that does not match the assignment it was built for. A
lenient double would let a procedure address the wrong run and still look green,
which is the failure mode these tests exist to exclude. `expected_violations`
inverts the check so the validator itself can be shown to bite.
"""

from __future__ import annotations

import json
import threading
import time
import typing as typ
from pathlib import Path

from cmd_mox.ipc import Invocation

from scrutineer_gh_fixtures import (
    ACTIONS_RUN_IDS,
    Assignment,
    CHECK_SUITE_EVENT,
    FAILED_STEP_LOG,
    GhDoubleOptions,
    LOG_RETRIEVAL_ERROR,
    STREAM_EVENT,
)

if typ.TYPE_CHECKING:
    from collections.abc import Callable, Sequence

T = typ.TypeVar("T")


class GhContractViolation(RuntimeError):
    """Raised when ``gh`` does not resolve to the test's double.

    Notes
    -----
    ``assert_gh_is_doubled`` in ``scrutineer_harness`` raises it. ``GhDouble``
    records argument mismatches in its ``violations`` list instead.
    """


def _flag_value(args: Sequence[str], flag: str) -> str | None:
    """Return the value following ``flag``, or None when it is absent."""
    if flag not in args:
        return None
    index = args.index(flag)
    if index + 1 >= len(args):
        return None
    return args[index + 1]


class GhDouble:
    """An argument-validating stand-in for the `gh` CLI.

    Every invocation is checked against the assignment before any canned output
    is returned, so a procedure that addresses the wrong repository, run,
    attempt, or commit fails loudly instead of quietly passing.

    Attributes
    ----------
    assignment : Assignment
        The candidate identity that every invocation is checked against.
    violations : list of str
        Messages for each call that breaks the assignment or is not expected, in the
        order the checks ran.
    bundle_dir : Path or None
        Directory that marker files are written to, or None when no marker is needed.
    """

    def __init__(
        self,
        assignment: Assignment,
        options: GhDoubleOptions | None = None,
        *,
        bundle_dir: Path | None = None,
    ) -> None:
        """Store the assignment, canned responses, and evidence bundle."""
        settings = options or GhDoubleOptions()
        stream = settings.stream
        rate = settings.rate_limit
        run = settings.run_attempt
        fallback = settings.fallback
        self.assignment = assignment
        self.pr_checks = fallback.pr_checks
        self.pr_checks_sequence = fallback.pr_checks_sequence
        self.pr_checks_delay = fallback.pr_checks_delay
        self.pr_checks_exit = fallback.pr_checks_exit
        self.pr_checks_stderr = fallback.pr_checks_stderr
        self.pr_checks_output = fallback.pr_checks_output
        self.status_check_rollup = fallback.status_check_rollup
        self.status_check_rollup_sequence = (
            fallback.status_check_rollup_sequence
        )
        self.pr_view_head_sequence = fallback.pr_view_head_sequence
        self.pr_view_exit = fallback.pr_view_exit
        self.pr_view_stderr = fallback.pr_view_stderr
        self.pr_view_delay = fallback.pr_view_delay
        self.pr_view_base = fallback.pr_view_base
        self.recheck_exit = fallback.recheck_exit
        self.recheck_stderr = fallback.recheck_stderr
        self.graphql_rollup = fallback.graphql_rollup
        self.graphql_rate_limit_calls = frozenset(
            rate.graphql_rate_limit_calls
        )
        self.graphql_calls = 0
        self.run_base = fallback.run_base
        self.run_base_rate_limit = rate.run_base_rate_limit
        self.pr_view_rate_limit_after = rate.pr_view_rate_limit_after
        self.pr_view_exit_sequence = fallback.pr_view_exit_sequence
        self.pr_view_omit_base_after = fallback.pr_view_omit_base_after
        self.pr_view_count = 0
        self.run_list = run.run_list
        self.candidate = run.candidate
        self.latest_attempt = run.latest_attempt or assignment.attempt
        self.watch_exit = run.watch_exit
        self.watch_delay = run.watch_delay
        self.watch_stderr = run.watch_stderr
        self.rate_limit_reset = rate.rate_limit_reset
        self.logs_exit = run.logs_exit
        self.event_exit = stream.event_exit
        self.event_delay = stream.event_delay
        self.handshake_after_pending = stream.handshake_after_pending
        self.pending_served = threading.Event()
        self.event_notices = stream.event_notices
        self.event_events = stream.event_events
        self.bundle_dir = bundle_dir
        self.watcher_marker = run.watcher_marker
        self.event_marker = stream.event_marker
        self.violations: list[str] = []
        self._records: list[tuple[list[str], float]] = []
        self._record_lock = threading.Lock()
        self._cursors: dict[str, int] = {}

    # -- validation -------------------------------------------------------- #

    def _require(self, condition: bool, message: str) -> None:  # noqa: FBT001
        """Record ``message`` as a violation when ``condition`` is false."""
        if not condition:
            self.violations.append(message)

    def _check_repo(self, args: Sequence[str]) -> None:
        """Require ``--repo`` to name the assigned repository."""
        repo = _flag_value(args, "--repo")
        self._require(
            repo == self.assignment.repo,
            f"--repo must be {self.assignment.repo!r}, got {repo!r}",
        )

    def _check_flags(self, args: Sequence[str], required: Sequence[str]) -> None:
        """Require every flag in ``required`` to appear in ``args``."""
        missing = [flag for flag in required if flag not in args]
        self._require(not missing, f"missing required flags {missing} in {list(args)}")

    def _check_positional(self, args: Sequence[str], expected: str, what: str) -> None:
        """Require the positional identifier (``what``) to equal ``expected``."""
        # The identifier is the first argument that is neither a subcommand nor
        # a flag or flag value, which is where every documented call puts it.
        positional = args[2] if len(args) > 2 else None
        self._require(
            positional == expected,
            f"{what} must be {expected!r}, got {positional!r}",
        )

    # -- responses --------------------------------------------------------- #

    def _default_candidate(self) -> dict[str, object]:
        """Return a completed, failed CI run for the assigned commit and attempt."""
        return {
            "databaseId": int(self.assignment.run_id),
            "workflowName": "CI",
            "event": "pull_request",
            "headSha": self.assignment.expected_sha,
            "status": "completed",
            "conclusion": "failure",
            "attempt": int(self.assignment.attempt),
            "url": (
                f"https://github.com/{self.assignment.repo}/actions/runs/"
                f"{self.assignment.run_id}/attempts/{self.assignment.attempt}"
            ),
            "jobs": [
                {
                    "completedAt": "2026-09-10T14:18:10Z",
                    "conclusion": "failure",
                    "databaseId": 102907385381,
                    "name": "Makefile gates",
                    "startedAt": "2026-09-10T14:17:37Z",
                    "status": "completed",
                    "url": (
                        f"https://github.com/{self.assignment.repo}/actions/runs/"
                        f"{self.assignment.run_id}/job/102907385381"
                    ),
                    "steps": [
                        {
                            "conclusion": "failure",
                            "name": "Run CI gate sequence",
                            "number": 5,
                            "status": "completed",
                        },
                    ],
                }
            ],
        }

    def _default_run_list(self) -> list[dict[str, object]]:
        """Return one successful CI run per ID in ``ACTIONS_RUN_IDS``."""
        return [
            {
                "databaseId": int(run_id),
                "workflowName": "CI",
                "event": "pull_request",
                "headSha": self.assignment.expected_sha,
                "status": "completed",
                "conclusion": "success",
            }
            for run_id in ACTIONS_RUN_IDS
        ]

    def _pr_url(self) -> str:
        """Return the web URL of the assigned pull request."""
        return (
            f"https://github.com/{self.assignment.repo}/pull/"
            f"{self.assignment.pr_number}"
        )

    def _next_from(
        self,
        name: str,
        sequence: Sequence[T] | None,
        default: T,
    ) -> T:
        """Return the next canned value without mutating the sequence."""
        if not sequence:
            return default
        index = self._cursors.get(name, 0)
        value = sequence[min(index, len(sequence) - 1)]
        self._cursors[name] = index + 1
        return value

    def _next_pr_checks(self) -> str:
        """Return the next canned `gh pr checks` output."""
        return self._next_from(
            "pr_checks", self.pr_checks_sequence, self.pr_checks
        )

    def _next_status_rollup(self) -> Sequence[dict[str, object]]:
        """Return the next canned status rollup."""
        return self._next_from(
            "rollup",
            self.status_check_rollup_sequence,
            self.status_check_rollup,
        )

    def _next_view_head(self) -> str:
        """Return the next canned PR head read by `gh pr view`."""
        return self._next_from(
            "head",
            self.pr_view_head_sequence,
            self.assignment.expected_sha,
        )

    def _next_view_exit(self) -> int:
        """Return the next canned `gh pr view` exit status."""
        return self._next_from(
            "exit", self.pr_view_exit_sequence, self.pr_view_exit
        )

    def _handle_pr(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Validate a PR command and dispatch to its view or checks handler."""
        self._check_repo(args)
        self._check_positional(args, self.assignment.pr_number, "PR number")
        if args[1] == "view":
            return self._handle_pr_view(args)
        return self._handle_pr_checks(args)

    def _handle_pr_view(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh pr view`` with the requested PR fields."""
        self._check_flags(args, ["--json"])
        if _flag_value(args, "--jq") == ".url":
            return (f"{self._pr_url()}\n", "", 0)
        self.pr_view_count += 1
        view_exit = self._next_view_exit()
        if view_exit != 0:
            return ("", self.pr_view_stderr, view_exit)
        if self.pr_view_delay:
            time.sleep(self.pr_view_delay)
        if self.pr_view_rate_limit_after is not None \
            and self.pr_view_count > self.pr_view_rate_limit_after:
            return (
                "",
                "HTTP 429: API rate limit exceeded. Retry-After: 600\n",
                1,
            )
        rollup = list(self._next_status_rollup())
        if self.handshake_after_pending and any(
            entry.get("status") == "IN_PROGRESS"
            or entry.get("state") in {"PENDING", "EXPECTED"}
            for entry in rollup
        ):
            self.pending_served.set()
        payload = {
            "number": int(self.assignment.pr_number),
            "headRefOid": self._next_view_head(),
            "baseRefName": self.assignment.base_ref,
            "baseRefOid": self.pr_view_base or self.assignment.base_oid,
            "url": self._pr_url(),
            "statusCheckRollup": rollup,
        }
        if self.pr_view_omit_base_after is not None \
            and self.pr_view_count > self.pr_view_omit_base_after:
            payload.pop("baseRefOid")
        requested = (_flag_value(args, "--json") or "").split(",")
        payload = {
            key: value for key, value in payload.items() if key in requested
        }
        return (json.dumps(payload), "", 0)

    def _handle_pr_checks(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh pr checks`` with the recorded table."""
        if self.pr_checks_delay:
            time.sleep(self.pr_checks_delay)
        output = (
            self.pr_checks_output
            if self.pr_checks_output is not None
            else self._next_pr_checks()
        )
        return (output, self.pr_checks_stderr, self.pr_checks_exit)

    def _handle_run_list(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh run list`` after checking the commit filter and flags."""
        self._check_repo(args)
        self._check_flags(args, ["--commit", "--limit", "--json"])
        commit = _flag_value(args, "--commit")
        self._require(
            commit == self.assignment.expected_sha,
            f"--commit must be {self.assignment.expected_sha!r}, got {commit!r}",
        )
        runs = self._default_run_list() if self.run_list is None else self.run_list
        return (json.dumps(list(runs)), "", 0)

    def _handle_run_watch(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh run watch``: mark the call, optionally delay, then exit."""
        self._check_repo(args)
        self._check_positional(args, self.assignment.run_id, "run ID")
        self._check_flags(args, ["--exit-status", "--interval"])
        if self.bundle_dir is not None:
            # Written before sleeping so it survives the SIGTERM that `timeout`
            # sends, which is what stops the journal witnessing the call.
            (self.bundle_dir / self.watcher_marker).touch()
        if self.watch_delay:
            time.sleep(self.watch_delay)
        return (f"✓ {self.assignment.repo} CI\n", self.watch_stderr, self.watch_exit)

    def _handle_run_view(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh run view`` with the failed-step log or the run's JSON."""
        self._check_repo(args)
        self._check_positional(args, self.assignment.run_id, "run ID")
        if "--attempt" in args:
            attempt = _flag_value(args, "--attempt")
            self._require(
                attempt == self.assignment.attempt,
                f"--attempt must be {self.assignment.attempt!r}, got {attempt!r}",
            )
        if "--log-failed" in args:
            self._check_flags(args, ["--attempt"])
            if self.logs_exit:
                return ("", LOG_RETRIEVAL_ERROR, self.logs_exit)
            return (FAILED_STEP_LOG, "", 0)
        self._check_flags(args, ["--json"])
        requested = [
            field.strip()
            for field in (_flag_value(args, "--json") or "").split(",")
            if field.strip()
        ]
        candidate = (
            self._default_candidate() if self.candidate is None else dict(self.candidate)
        )
        if (
            set(requested) == {"attempt", "status", "conclusion", "headSha"}
            and self.recheck_exit != 0
        ):
            return ("", self.recheck_stderr, self.recheck_exit)
        if "attempt" in requested and self.latest_attempt is not None:
            candidate["attempt"] = int(self.latest_attempt)
        if requested:
            candidate = {
                key: value for key, value in candidate.items() if key in requested
            }
        return (json.dumps(candidate), "", 0)

    def _handle_api(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Dispatch a doubled gh api endpoint."""
        path = next((arg for arg in args[1:] if not arg.startswith("-")), "")
        if path == "rate_limit":
            return self._handle_rate_limit(args)
        if path.startswith("repos/") and "/actions/runs/" in path:
            return self._handle_run_base(path)
        if path == "graphql":
            return self._handle_graphql(args)
        self.violations.append(f"unexpected gh api path: {path}")
        return ("", f"unexpected gh api path: {path}\n", 2)

    def _handle_rate_limit(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer the rate-limit quota read."""
        self._check_flags(args, ["--jq"])
        reset = self.rate_limit_reset or 0
        return (f"{reset}\n", "", 0)

    def _handle_run_base(self, path: str) -> tuple[str, str, int]:
        """Answer the workflow-run metadata read."""
        repo_path = self.assignment.repo
        if repo_path.count("/") == 2:
            repo_path = repo_path.split("/", 1)[1]
        expected_prefix = (
            f"repos/{repo_path}/actions/runs/{self.assignment.run_id}"
        )
        self._require(
            path == expected_prefix,
            f"run path must be {expected_prefix!r}, got {path!r}",
        )
        if self.run_base_rate_limit:
            return (
                "",
                "HTTP 429: API rate limit exceeded. Retry-After: 600\n",
                1,
            )
        return (
            json.dumps(
                {
                    "pull_requests": [
                        {
                            "number": int(self.assignment.pr_number),
                            "base": {
                                "sha": (
                                    self.assignment.base_oid
                                    if self.run_base is None
                                    else self.run_base
                                )
                            },
                        }
                    ]
                }
            ),
            "",
            0,
        )

    def _handle_graphql(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer the provider rollup GraphQL query."""
        fields = {}
        for index, arg in enumerate(args):
            if arg == "-f" and index + 1 < len(args):
                key, _, value = args[index + 1].partition("=")
                fields[key] = value
        repo_path = self.assignment.repo
        if repo_path.count("/") == 2:
            repo_path = repo_path.split("/", 1)[1]
        owner, _, name = repo_path.partition("/")
        self._require(
            fields.get("owner") == owner
            and fields.get("name") == name
            and fields.get("oid") == self.assignment.expected_sha,
            f"GraphQL inputs must address {owner}/{name}"
            f"@{self.assignment.expected_sha}, got {fields}",
        )
        self.graphql_calls += 1
        if self.graphql_calls in self.graphql_rate_limit_calls:
            return (
                "",
                "HTTP 429: API rate limit exceeded. Retry-After: 600\n",
                1,
            )
        nodes = list(self.graphql_rollup or ())
        payload = {
            "data": {
                "repository": {
                    "object": {
                        "statusCheckRollup": {
                            "contexts": {
                                "pageInfo": {"hasNextPage": False},
                                "nodes": nodes,
                            }
                        }
                    }
                }
            }
        }
        return (json.dumps(payload), "", 0)

    def _handle_event_listen(self, args: Sequence[str]) -> tuple[str, str, int]:
        """Answer ``gh event listen`` with recorded notices, events, and status."""
        self._check_flags(args, ["--resource", "--event", "--timeout"])
        resource = _flag_value(args, "--resource")
        self._require(
            resource == self._pr_url(),
            f"--resource must be {self._pr_url()!r}, got {resource!r}",
        )
        event = _flag_value(args, "--event")
        self._require(
            event == CHECK_SUITE_EVENT,
            f"--event must be {CHECK_SUITE_EVENT!r}, got {event!r}",
        )
        timeout = _flag_value(args, "--timeout")
        self._require(
            bool(timeout),
            f"--timeout must bound the listener, got {timeout!r}",
        )
        if self.bundle_dir is not None:
            (self.bundle_dir / self.event_marker).touch()
        if self.handshake_after_pending:
            if not self.pending_served.wait(timeout=10):
                self.violations.append(
                    "the pending read did not precede listener exit"
                )
        elif self.event_delay:
            time.sleep(self.event_delay)
        notices = (
            ("Listening for events.\n",)
            if self.event_notices is None
            else tuple(self.event_notices)
        )
        events = (
            (STREAM_EVENT,)
            if self.event_events is None
            else tuple(self.event_events)
        )
        return ("".join(events), "".join(notices), self.event_exit)

    def handler(self) -> Callable[[Invocation], tuple[str, str, int]]:
        """Return the cmd-mox handler for the doubled `gh`."""

        def handle(invocation: Invocation) -> tuple[str, str, int]:
            """Record the call and route it to the matching ``gh`` handler."""
            args = list(invocation.args)
            with self._record_lock:
                self._records.append((args, time.time()))
            match args[:2]:
                case ["pr", "view"] | ["pr", "checks"]:
                    return self._handle_pr(args)
                case ["run", "list"]:
                    return self._handle_run_list(args)
                case ["run", "watch"]:
                    return self._handle_run_watch(args)
                case ["run", "view"]:
                    return self._handle_run_view(args)
                case ["event", "listen"]:
                    return self._handle_event_listen(args)
                case ["api", _]:
                    return self._handle_api(args)
                case _:
                    self.violations.append(f"unexpected gh invocation: {args}")
                    return ("", f"unexpected gh invocation: {args}\n", 2)

        return handle

    @property
    def invocations(self) -> list[list[str]]:
        """Return recorded argument lists in call order."""
        with self._record_lock:
            return [args for args, _ in self._records]

    def calls(self, *prefix: str) -> list[list[str]]:
        """Return recorded invocations whose leading arguments match."""
        width = len(prefix)
        with self._record_lock:
            return [
                args
                for args, _ in self._records
                if tuple(args[:width]) == prefix
            ]

    def call_times(self, *prefix: str) -> list[float]:
        """Return wall-clock start times for matching invocations."""
        width = len(prefix)
        with self._record_lock:
            return [
                when
                for args, when in self._records
                if tuple(args[:width]) == prefix
            ]
