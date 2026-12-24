"""Property-based checks for the Scrutineer scripts' rate-limit and wait policy.

Covered here: the back-off that ``probe_and_record_rate_limit`` and ``rate_limit_policy``
choose, the bound on ``fetch_rate_limit_state``, the recovery probe and the
nanosecond clock in ``agents/scripts/scrutineer-rate-limit``, and the precedence of
``decide_checkpoint`` and ``decide_confirmation`` in
``agents/scripts/scrutineer-checks``. The example tests that run the scripts
against a doubled ``gh`` stay the readable contract.

A process per generated case would be too slow, so each example is a batch: one
Bash process sources the libraries, reads one case per line and writes one
result per line. ``timeout`` is replaced by a shell function, so no probe
reaches ``gh`` and each result shows the bound and host that were asked for.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st
import pytest
from scrutineer_diagnostics import outcome

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "agents" / "scripts"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")

#: Few examples, many cases in each.
SETTINGS = settings(deadline=None, max_examples=5)

#: Field separator: not whitespace, so ``read`` keeps empty fields.
SEP = "\x1f"

#: Clock values near enough to one another to meet on either side and exactly.
INSTANT = st.integers(min_value=1, max_value=400)
#: A header or state value that may be missing.
MAYBE_INSTANT = st.one_of(st.just(""), INSTANT.map(str))
#: A ``remaining reset`` probe answer, or none.
QUOTA = st.one_of(
    st.just(""),
    st.tuples(st.sampled_from([0, 0, 1, 40]), st.integers(0, 400)).map(
        lambda pair: f"{pair[0]} {pair[1]}"
    ),
)
#: ``OWNER/REPO`` or ``HOST/OWNER/REPO`` with the host the probe should use.
REPOSITORY = st.sampled_from(
    [("owner/name", "github.com"), ("ghe.test/owner/name", "ghe.test")]
)


def batch_of(case: st.SearchStrategy[tuple]) -> st.SearchStrategy[list[tuple]]:
    """Return a strategy for the cases one shell process evaluates.

    Parameters
    ----------
    case : SearchStrategy[tuple]
        Strategy for one case.

    Returns
    -------
    SearchStrategy[list[tuple]]
        Strategy for lists of 10 to 30 cases.
    """
    return st.lists(case, min_size=10, max_size=30)


def run_batch(body: str, cases: list[tuple], names: str) -> list[list[str]]:
    """Run ``body`` once per case in one Bash process and return its fields.

    ``names`` are the shell variables each case's values are read into. ``body``
    must print exactly one line, its fields separated by ``SEP``.

    Parameters
    ----------
    body : str
        Shell code run once per case. It must print exactly one line, with its fields
        separated by ``SEP``.
    cases : list of tuple
        Case values. Each case is written as one input line, its values joined by
        ``SEP``.
    names : str
        Space-separated shell variable names that each case's values are read into.

    Returns
    -------
    list of list of str
        The fields printed for each case, in order.

    Raises
    ------
    AssertionError
        If the shell exits non-zero, writes to stderr, or prints a number of lines
        that differs from the number of cases.
    """
    script = "\n".join(
        [
            "set -uo pipefail",
            f'source "{SCRIPTS_DIR / "scrutineer-common"}"',
            f'source "{SCRIPTS_DIR / "scrutineer-rate-limit"}"',
            f'source "{SCRIPTS_DIR / "scrutineer-checks"}"',
            f"while IFS=$'\\x1f' read -r {names}; do",
            body,
            "done",
        ]
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"BASH_ENV", "GH_HOST", "SCRUTINEER_NOW", "SCRUTINEER_NOW_NS"}
        and not key.startswith("BASH_FUNC_")
    }
    with tempfile.TemporaryDirectory() as work:
        completed = subprocess.run(  # noqa: S603 - resolved bash, fixed script.
            [BASH, "-c", script],
            cwd=work,
            env=environment,
            input="".join(SEP.join(map(str, case)) + "\n" for case in cases),
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )
        assert (completed.returncode, completed.stderr) == (0, ""), outcome(
            Path(work), completed
        )
        lines = completed.stdout.split("\n")[:-1]
        assert len(lines) == len(cases), outcome(
            Path(work), completed, "every case prints one line"
        )
    return [line.split(SEP) for line in lines]


# -- rate_limit_policy ------------------------------------------------------- #


@SETTINGS
@given(cases=batch_of(st.tuples(INSTANT, MAYBE_INSTANT, MAYBE_INSTANT, QUOTA, INSTANT)))
@example(cases=[(100, "", "1000", "0 300", 0)])
@example(cases=[(100, "", "1000", "5 300", 0)])
@example(cases=[(100, "1", "", "0 50", 0)])
def test_the_policy_never_shortens_a_known_back_off(cases: list[tuple]) -> None:
    """No input lowers a bound that the headers or prior state already named."""
    results = run_batch(
        'rate_limit_policy "$now" "$retry" "$reset" "$quota" "$existing"\n'
        'printf "%s\\n" "$policy_backoff"',
        cases,
        "now retry reset quota existing",
    )

    for case, (chosen,) in zip(cases, results, strict=True):
        now, retry, reset, quota, existing = case
        backoff = int(chosen)
        assert backoff >= existing, (case, chosen)
        if retry:
            assert backoff >= now + int(retry), (case, chosen)
        if reset and int(reset) > now:
            assert backoff >= int(reset), (case, chosen)
        if quota:
            remaining, reset_at = map(int, quota.split())
            if remaining == 0 and reset_at > 0:
                assert backoff >= max(now + 60, reset_at), (case, chosen)


@SETTINGS
@given(cases=batch_of(st.tuples(INSTANT, QUOTA)))
def test_the_quota_alone_decides_when_nothing_else_is_known(
    cases: list[tuple],
) -> None:
    """Without headers: exhausted waits for the reset, at least a minute."""
    results = run_batch(
        'rate_limit_policy "$now" "" "" "$quota" 0\nprintf "%s\\n" "$policy_backoff"',
        cases,
        "now quota",
    )

    for (now, quota), (chosen,) in zip(cases, results, strict=True):
        remaining, reset_at = map(int, quota.split()) if quota else (0, 0)
        if remaining > 0:
            expected = now + 60
        elif reset_at > 0:
            expected = max(now + 60, reset_at)
        else:
            expected = 0
        assert int(chosen) == expected, (now, quota)


# -- probe_and_record_rate_limit -------------------------------------------- # #

#: Writes the case's state and headers, records them and reports the outcome.
RECORD = r"""
rm -f status-check.* probed
printf '%s\n' "$existing" > status-check.backoff
: > response.stderr
if [ -n "$retry" ]; then echo "Retry-After: $retry" >> response.stderr; fi
if [ -n "$reset" ]; then echo "x-ratelimit-reset: $reset" >> response.stderr; fi
timeout() { : > probed; printf '%s\n' "$quota"; }
SCRUTINEER_NOW=$now status_state_dir=$PWD repo=owner/name
probe_and_record_rate_limit response.stderr core "$deadline"
probed_flag=0 blocked=0 due=0
[ -e probed ] && probed_flag=1
[ -e status-check.blocked ] && blocked=1
[ -e status-check.recovery-due ] && due=$(tr '\n' ' ' < status-check.recovery-due)
printf '%s\x1f%s\x1f%s\x1f%s\n' \
  "$probed_flag" "$(cat status-check.backoff)" "$blocked" "$due"
"""


@SETTINGS
@given(
    cases=batch_of(
        st.tuples(
            INSTANT,
            MAYBE_INSTANT,
            MAYBE_INSTANT,
            QUOTA,
            st.one_of(st.just(0), INSTANT),
            st.one_of(st.just(0), INSTANT),
        )
    )
)
@example(cases=[(100, "", "1000", "0 300", 0, 0)])
@example(cases=[(100, "", "1000", "5 300", 0, 0)])
@example(cases=[(100, "", "", "", 0, 100)])
def test_the_quota_is_probed_only_when_no_header_or_state_bounds_the_wait(
    cases: list[tuple],
) -> None:
    """A header's reset is kept, and only an unbounded limit reads the quota."""
    results = run_batch(RECORD, cases, "now retry reset quota existing deadline")

    for case, result in zip(cases, results, strict=True):
        now, retry, reset, _quota, existing, deadline = case
        probed, backoff, blocked, due = result
        future_reset = int(reset) if reset and int(reset) > now else 0
        wanted = not retry and not future_reset and existing <= now
        out_of_time = wanted and 0 < deadline <= now
        assert probed == str(int(wanted and not out_of_time)), (case, result)
        if out_of_time:
            assert due.split() == ["core", str(now + 60)], (case, result)
            assert (int(backoff), blocked) == (existing, "0"), (case, result)
            continue
        assert due == "0", (case, result)
        known = [existing, future_reset, now + int(retry) if retry else 0]
        assert int(backoff) >= max(known), (case, result)
        if probed != "1":
            assert blocked == str(int(max(known) <= now)), (case, result)


# -- fetch_rate_limit_state -------------------------------------------------------- #


@SETTINGS
@given(
    cases=batch_of(st.tuples(st.one_of(st.just(0), INSTANT), INSTANT, REPOSITORY)).map(
        lambda cases: [(deadline, now, *repo) for deadline, now, repo in cases]
    )
)
@example(
    cases=[(105, 100, "owner/name", "github.com"), (100, 100, "a/b", "github.com")]
)
def test_the_probe_never_outlasts_the_deadline(cases: list[tuple]) -> None:
    """The bound is five seconds or the time left; with none left, no probe."""
    results = run_batch(
        'timeout() { echo "$1 ${6}"; }\n'
        'fetch_rate_limit_state core "$deadline" "$now"\n'
        'printf "%s\\x1f%s\\n" "$probe_state" "$probe_recovery_due"',
        cases,
        "deadline now repo host",
    )

    for case, (state, due) in zip(cases, results, strict=True):
        deadline, now, _repo, host = case
        if 0 < deadline <= now:
            assert (state, due) == ("", "1"), (case, (state, due))
            continue
        bound = min(5, deadline - now) if deadline else 5
        assert (state, due) == (f"{bound}s {host}", "0"), (case, (state, due))


# -- recovery and clock ------------------------------------------------------ #

#: Arranges a due recovery, runs it and reports what it left behind.
RECOVER = r"""
rm -f status-check.* asked
if [ -n "$not_before" ]; then
  printf 'core\n%s\n' "$not_before" > status-check.recovery-due
fi
printf '%s\n' "$existing" > status-check.backoff
timeout() { echo "$1 $6" > asked; printf '%s\n' "$answer"; }
status_state_dir=$PWD
status=0
apply_rate_limit_recovery "$budget" || status=$?
asked='' blocked=0 kept=0
[ -e asked ] && asked=$(cat asked)
[ -e status-check.blocked ] && blocked=1
[ -e status-check.recovery-due ] && kept=1
printf '%s\x1f%s\x1f%s\x1f%s\x1f%s\n' \
  "$status" "$asked" "$(cat status-check.backoff)" "$blocked" "$kept"
"""


@SETTINGS
@given(
    cases=batch_of(
        st.tuples(
            st.one_of(st.just(""), INSTANT),
            st.one_of(st.just(""), st.just("0"), INSTANT.map(str)),
            INSTANT,
            st.integers(0, 9),
            REPOSITORY,
        )
    ).map(lambda cases: [(*case[:4], *case[4]) for case in cases])
)
@example(cases=[(10, "300", 200, 5, "owner/name", "github.com")])
@example(cases=[(300, "200", 10, 5, "owner/name", "github.com")])
@example(cases=[(10, "200", 300, 9, "ghe.test/o/n", "ghe.test")])
def test_recovery_takes_the_latest_known_bound_or_blocks(cases: list[tuple]) -> None:
    """A due recovery asks once, within five seconds, and keeps the later time."""
    results = run_batch(RECOVER, cases, "not_before answer existing budget repo host")

    for case, result in zip(cases, results, strict=True):
        not_before, answer, existing, budget, _repo, host = case
        status, asked, backoff, blocked, kept = result
        if not_before == "" or budget == 0:
            expected = "0" if not_before == "" else "1"
            assert (status, asked, blocked) == (expected, "", "0"), (case, result)
            assert (int(backoff), kept) == (existing, str(int(not_before != ""))), (
                case,
                result,
            )
            continue
        usable = answer not in {"", "0"}
        expected = "2" if usable else "3"
        assert (status, asked, kept) == (expected, f"{min(budget, 5)}s {host}", "0"), (
            case,
            result,
        )
        latest = max(int(answer), not_before, existing) if usable else existing
        assert (int(backoff), blocked) == (latest, str(int(not usable))), (case, result)


@SETTINGS
@given(cases=batch_of(st.tuples(MAYBE_INSTANT, MAYBE_INSTANT)))
@example(cases=[("", ""), ("7", ""), ("", "7")])
def test_the_nanosecond_clock_follows_its_overrides(cases: list[tuple]) -> None:
    """``SCRUTINEER_NOW_NS`` wins, then ``SCRUTINEER_NOW``, then the clock."""
    results = run_batch(
        "SCRUTINEER_NOW_NS=$exact SCRUTINEER_NOW=$seconds\n"
        'printf "%s\\n" "$(now_epoch_ns)"',
        cases,
        "exact seconds",
    )

    for (exact, seconds), (clock,) in zip(cases, results, strict=True):
        if exact:
            assert clock == exact, (
                "SCRUTINEER_NOW_NS must win over the other clocks: (exact, seconds, "
                f"clock)={(exact, seconds, clock)!r}"
            )
        elif seconds:
            assert clock == f"{seconds}000000000", (
                "SCRUTINEER_NOW must set the clock when SCRUTINEER_NOW_NS is unset: "
                f"(exact, seconds, clock)={(exact, seconds, clock)!r}"
            )
        else:
            assert len(clock) >= 19, "the real clock counts nanoseconds"


# -- checkpoint decisions ---------------------------------------------------- #

#: A revision that is missing, the expected one or another one.
REVISION = st.sampled_from(["", "expected", "moved", "expected"])
FLAG = st.sampled_from(["", "0", "1", "1"])
PROVIDER = st.sampled_from(["", "ok", "ok", "rate-limited", "incomplete", "failed"])


@SETTINGS
@given(
    cases=batch_of(
        st.tuples(
            st.sampled_from(["", "ok", "ok", "deferred", "rate-limited", "failed"]),
            REVISION,
            REVISION,
            PROVIDER,
            FLAG,
        )
    )
)
def test_a_checkpoint_confirms_only_clean_current_evidence(
    cases: list[tuple],
) -> None:
    """A failed or superseded observation outranks a terminal check set."""
    results = run_batch(
        "dc_expected_head=expected dc_expected_base=expected\n"
        "decide_checkpoint\n"
        'printf "%s\\n" "$checkpoint_decision"',
        cases,
        "dc_reconcile dc_live_head dc_live_base dc_provider_result dc_terminal",
    )

    for case, (decision,) in zip(cases, results, strict=True):
        reconcile, head, base, provider, terminal = case
        if reconcile in {"rate-limited", "failed"}:
            expected = "observation-error"
        elif reconcile == "deferred":
            expected = "continue"
        elif not head or not base:
            expected = "observation-error"
        elif (head, base) != ("expected", "expected"):
            expected = "superseded"
        elif provider == "rate-limited":
            expected = "observation-error"
        elif provider != "incomplete" and terminal == "1":
            expected = "confirm"
        else:
            expected = "continue"
        assert decision == expected, (case, decision)


@SETTINGS
@given(cases=batch_of(st.tuples(PROVIDER, PROVIDER, REVISION, REVISION, FLAG)))
def test_a_confirmation_is_terminal_only_for_clean_current_evidence(
    cases: list[tuple],
) -> None:
    """A failed or superseded confirmation outranks a terminal check set."""
    results = run_batch(
        "dc_expected_head=expected dc_expected_base=expected\n"
        "decide_confirmation\n"
        'printf "%s\\n" "$checkpoint_decision"',
        cases,
        "dc_provider_result dc_confirm_result dc_confirm_head dc_confirm_base"
        " dc_confirm_terminal",
    )

    for case, (decision,) in zip(cases, results, strict=True):
        provider, confirm, head, base, terminal = case
        if provider == "rate-limited" or confirm != "ok":
            expected = "observation-error"
        elif not head or not base:
            expected = "continue"
        elif (head, base) != ("expected", "expected"):
            expected = "superseded"
        elif terminal == "1":
            expected = "terminal"
        else:
            expected = "continue"
        assert decision == expected, (case, decision)
