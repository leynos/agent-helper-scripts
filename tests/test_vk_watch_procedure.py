"""Run the documented ``vk watch`` procedure against a stub ``vk``.

``skills/pr-babysitting/references/operations.md`` publishes one ``bash`` block
under ``Prefer `vk watch```. These tests extract that block and execute it, with
``bash -e`` and a stub ``vk`` first on ``PATH``, so editing the documented
command changes what is tested. The stub records each call's arguments and
replays a scripted stdout, stderr and exit status.

The block's last line reports ``vk_outcome``, ``vk_status`` and ``vk_run``;
choosing between Event Streams and polling stays with the agent. Negative
controls remove the retry and the ``|| vk_status=$?`` capture from the block
and require the matching assertion to fail, so neither feature can quietly
disappear. Nothing here reaches GitHub or the network.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ROOT / "skills/pr-babysitting/references/operations.md"
HEAD_SHA = "0123456789abcdef0123456789abcdef01234567"
BASE_SHA = "89abcdef0123456789abcdef0123456789abcdef"
PR_URL = "https://github.com/OWNER/REPO/pull/7"
#: The stub clock's first reading, and the budget most tests give the block.
NOW = 1_700_000_000
BUDGET = 2700
MAX_TIMEOUT = 86400


def _args(*, required: bool, seconds: int = BUDGET) -> str:
    """Return the ``vk`` arguments the block must pass for ``seconds`` left."""
    flag = "--required " if required else ""
    return (
        f"watch {flag}--expect-head {HEAD_SHA} --timeout {seconds}s "
        f"--json {PR_URL}"
    )


REQUIRED_ARGS = _args(required=True)
PLAIN_ARGS = _args(required=False)

STUB = """#!/bin/bash
n=$(( $(cat "$VK_STUB_DIR/count" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$VK_STUB_DIR/count"
echo "$*" >>"$VK_STUB_DIR/calls"
[ -f "$VK_STUB_DIR/$n.out" ] && cat "$VK_STUB_DIR/$n.out"
[ -f "$VK_STUB_DIR/$n.err" ] && cat "$VK_STUB_DIR/$n.err" >&2
exit "$(cat "$VK_STUB_DIR/$n.rc")"
"""

# `gh pr view` for the live head and base; replays one scripted reply.
GH = """#!/bin/bash
echo "$*" >>"$VK_STUB_DIR/gh-calls"
[ -f "$VK_STUB_DIR/gh.out" ] && cat "$VK_STUB_DIR/gh.out"
exit "$(cat "$VK_STUB_DIR/gh.rc")"
"""

# A date that reads ``+%s`` from a script, one line per call, so a test can
# move the clock between the block's budget checks.
CLOCK = """#!/bin/bash
[ "$*" = "+%s" ] || exec /bin/date "$@"
n=$(( $(cat "$VK_STUB_DIR/clock.n" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$VK_STUB_DIR/clock.n"
line=$(sed -n "${n}p" "$VK_STUB_DIR/clock")
echo "${line:-$(tail -n 1 "$VK_STUB_DIR/clock")}"
"""

pytestmark = pytest.mark.skipif(
    shutil.which("jq") is None or shutil.which("timeout") is None,
    reason="jq and timeout are required by the documented procedure",
)


def _procedure_block() -> str:
    """Return the one ``bash`` fence of the ``Prefer `vk watch``` section."""
    text = OPERATIONS.read_text(encoding="utf-8")
    body = re.search(
        r"^### Prefer `vk watch`\n(.*?)(?=^##+ )", text, re.M | re.S
    )
    assert body is not None, "operations.md must keep the `vk watch` section"
    fences = re.findall(r"^```bash\n(.*?)^```", body.group(1), re.M | re.S)
    assert len(fences) == 1, "the section must publish exactly one bash block"
    return fences[0]


@dataclass
class _Step:
    """One scripted ``vk`` call."""

    rc: int
    out: str = ""
    err: str = ""


@dataclass
class _Result:
    """What running the block left behind."""

    stdout: str
    returncode: int
    stderr: str
    calls: list[str]
    gh_calls: list[str]
    files: dict[str, str]
    home_files: list[str]
    outcome: dict[str, str] = field(default_factory=dict)


def _diagnostic(code: str, exit_code: int) -> str:
    """Return one stderr diagnostic line as ``vk`` writes it."""
    return json.dumps(
        {"kind": "vk.watch.diagnostic", "code": code, "exit_code": exit_code}
    )


def _result_doc(**fields: object) -> str:
    """Return one stdout result document."""
    return json.dumps({"kind": "vk.watch.result", "verdict": "satisfied", **fields})


def _live(head: str = HEAD_SHA, base: str = BASE_SHA) -> _Step:
    """Return the ``gh pr view`` reply for a PR now at ``head`` and ``base``."""
    return _Step(0, json.dumps({"headRefOid": head, "baseRefOid": base}))


def _run_block(
    block: str,
    steps: list[_Step],
    tmp_path: Path,
    earlier: dict[str, str] | None = None,
    *,
    deadline: str | None = str(NOW + BUDGET),
    clock: tuple[int, ...] = (NOW,),
    base: str | None = BASE_SHA,
    live: _Step | None = None,
) -> _Result:
    """Execute ``block`` under ``bash -e`` with a stub ``vk`` and clock."""
    stub_dir = tmp_path / "stub"
    bin_dir = tmp_path / "bin"
    evidence = tmp_path / "evidence"
    home = tmp_path / "home"
    for directory in (stub_dir, bin_dir, evidence, home):
        directory.mkdir()
    for name, content in (earlier or {}).items():
        (evidence / name).write_text(content, encoding="utf-8")
    vk = bin_dir / "vk"
    vk.write_text(STUB, encoding="utf-8")
    vk.chmod(0o755)
    gh = bin_dir / "gh"
    gh.write_text(GH, encoding="utf-8")
    gh.chmod(0o755)
    reply = live or _live()
    (stub_dir / "gh.rc").write_text(str(reply.rc), encoding="utf-8")
    (stub_dir / "gh.out").write_text(reply.out, encoding="utf-8")
    date = bin_dir / "date"
    date.write_text(CLOCK, encoding="utf-8")
    date.chmod(0o755)
    (stub_dir / "clock").write_text(
        "".join(f"{reading}\n" for reading in clock), encoding="utf-8"
    )
    for number, step in enumerate(steps, start=1):
        (stub_dir / f"{number}.rc").write_text(str(step.rc), encoding="utf-8")
        (stub_dir / f"{number}.out").write_text(step.out, encoding="utf-8")
        (stub_dir / f"{number}.err").write_text(step.err, encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "VK_STUB_DIR": str(stub_dir),
        "head_sha": HEAD_SHA,
        "pr_url": PR_URL,
        "evidence_dir": str(evidence),
    }
    if deadline is not None:
        env["vk_deadline"] = deadline
    if base is not None:
        env["base_sha"] = base
    done = subprocess.run(
        ["bash", "-e", "-c", block],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls_file = stub_dir / "calls"
    calls = calls_file.read_text(encoding="utf-8").splitlines() if calls_file.exists() else []
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    gh_file = stub_dir / "gh-calls"
    return _Result(
        stdout=done.stdout,
        gh_calls=gh_file.read_text(encoding="utf-8").splitlines() if gh_file.exists() else [],
        stderr=done.stderr,
        returncode=done.returncode,
        calls=calls,
        files={
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(evidence.iterdir())
        },
        home_files=[str(p) for p in home.rglob("*")],
        outcome=dict(pair.split("=", 1) for pair in last.split() if "=" in pair),
    )


CASES = {
    "pass": (
        [_Step(0, _result_doc(evidence_complete=True, requirements_complete=True))],
        "pass", "0", [REQUIRED_ARGS],
    ),
    "pass without requirements_complete": (
        [_Step(0, _result_doc(evidence_complete=True))],
        "pass", "0", [REQUIRED_ARGS],
    ),
    "pass with evidence incomplete": (
        [_Step(0, _result_doc(evidence_complete=False, requirements_complete=True))],
        "pass-incomplete", "0", [REQUIRED_ARGS],
    ),
    "pass with requirements incomplete": (
        [_Step(0, _result_doc(evidence_complete=True, requirements_complete=False))],
        "pass-incomplete", "0", [REQUIRED_ARGS],
    ),
    "checks failed": (
        [_Step(1, _result_doc(verdict="failed", evidence_complete=True))],
        "failed", "1", [REQUIRED_ARGS],
    ),
    "host configuration missing": (
        [_Step(2, err=_diagnostic("host_config_missing", 2))],
        "fallback", "2", [REQUIRED_ARGS],
    ),
    "other usage error": (
        [_Step(2, err=_diagnostic("invalid_option", 2))],
        "usage", "2", [REQUIRED_ARGS],
    ),
    "authentication": (
        [_Step(3, err=_diagnostic("access_denied", 3))],
        "fallback", "3", [REQUIRED_ARGS],
    ),
    "superseded": (
        [_Step(4, err=_diagnostic("head_superseded", 4))],
        "superseded", "4", [REQUIRED_ARGS],
    ),
    "observation unavailable": (
        [_Step(5, err=_diagnostic("requirements_unavailable", 5))],
        "fallback", "5", [REQUIRED_ARGS],
    ),
    "timeout": (
        [_Step(8, err=_diagnostic("timeout", 8))],
        "timeout", "8", [REQUIRED_ARGS],
    ),
    "interrupted": ([_Step(130)], "interrupted", "130", [REQUIRED_ARGS]),
    "unlisted status": ([_Step(7)], "unexpected", "7", [REQUIRED_ARGS]),
    "no required checks, retry passes": (
        [
            _Step(5, err=_diagnostic("no_required_checks", 5)),
            _Step(0, _result_doc(evidence_complete=True)),
        ],
        "pass", "0", [REQUIRED_ARGS, PLAIN_ARGS],
    ),
    "no required checks, retry fails": (
        [
            _Step(5, err=_diagnostic("no_required_checks", 5)),
            _Step(1, _result_doc(verdict="failed", evidence_complete=True)),
        ],
        "failed", "1", [REQUIRED_ARGS, PLAIN_ARGS],
    ),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_outcome_status_and_vk_calls(case: str, tmp_path: Path) -> None:
    """Each documented exit is reported, with the documented ``vk`` calls."""
    steps, outcome, status, calls = CASES[case]

    result = _run_block(_procedure_block(), steps, tmp_path)

    assert result.returncode == 0, f"the block must finish under bash -e: {result.stdout}"
    assert result.outcome.get("vk_outcome") == outcome, f"{case}: wrong outcome"
    assert result.outcome.get("vk_status") == status, f"{case}: wrong final status"
    assert result.calls == calls, f"{case}: wrong vk calls"
    assert result.outcome.get("vk_run") == str(len(calls)), f"{case}: wrong run number"


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_invocation_keeps_its_own_files(case: str, tmp_path: Path) -> None:
    """Stdout, stderr and status are kept apart for every invocation."""
    steps, _, _, calls = CASES[case]

    result = _run_block(_procedure_block(), steps, tmp_path)

    expected = {
        f"vk-watch-{n}.{ext}" for n in range(1, len(calls) + 1) for ext in ("json", "err", "status")
    }
    if steps[-1].rc == 0:
        # A pass is checked against the live head and base, and that read is
        # evidence of the run it belongs to.
        last = len(calls)
        expected |= {f"vk-watch-{last}.live.json", f"vk-watch-{last}.live.err"}
    assert set(result.files) == expected, f"{case}: evidence files differ"
    for number, step in enumerate(steps, start=1):
        prefix = f"vk-watch-{number}"
        assert result.files[f"{prefix}.json"] == step.out, f"{case}: stdout {number}"
        assert result.files[f"{prefix}.err"] == step.err, f"{case}: stderr {number}"
        assert result.files[f"{prefix}.status"].strip() == str(step.rc), (
            f"{case}: status {number}"
        )


def _assert_retry_keeps_first_diagnostic(result: _Result) -> None:
    """Require the rerun, with the first _diagnostic kept beside the second."""
    assert len(result.calls) == 2, "no_required_checks must rerun the watch once"
    assert result.calls[1] == PLAIN_ARGS, "the rerun must drop --required"
    assert "no_required_checks" in result.files["vk-watch-1.err"], (
        "the rerun must not overwrite the first _diagnostic"
    )


def _assert_status_survives_errexit(result: _Result) -> None:
    """Require a non-zero ``vk`` exit to reach the reporting line under -e."""
    assert result.returncode == 0, "a non-zero vk exit must not end the shell"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the fallback must be reported after a non-zero exit"
    )


RETRY_STEPS = [
    _Step(5, err=_diagnostic("no_required_checks", 5)),
    _Step(0, _result_doc(evidence_complete=True)),
]
ERREXIT_STEPS = [_Step(3, err=_diagnostic("access_denied", 3))]


def test_the_retry_reruns_once_and_keeps_the_first_diagnostic(tmp_path: Path) -> None:
    """The documented block reruns without ``--required`` exactly once."""
    _assert_retry_keeps_first_diagnostic(
        _run_block(_procedure_block(), RETRY_STEPS, tmp_path)
    )


def test_a_failing_vk_does_not_end_the_shell_under_errexit(tmp_path: Path) -> None:
    """The documented block reaches its report after exit 3 under ``bash -e``."""
    _assert_status_survives_errexit(
        _run_block(_procedure_block(), ERREXIT_STEPS, tmp_path)
    )


def test_a_second_no_required_checks_is_not_retried_again(tmp_path: Path) -> None:
    """The rerun happens once, whatever the rerun reports."""
    steps = [_Step(5, err=_diagnostic("no_required_checks", 5))] * 2

    result = _run_block(_procedure_block(), steps, tmp_path)

    assert len(result.calls) == 2, "the rerun must not itself be rerun"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "a rerun that still exits 5 must report the fallback"
    )


def test_running_the_block_again_keeps_the_earlier_evidence(tmp_path: Path) -> None:
    """A restart after a timeout numbers its files after the earlier ones."""
    earlier = {
        "vk-watch-1.json": "",
        "vk-watch-1.err": _diagnostic("timeout", 8),
        "vk-watch-1.status": "8\n",
    }
    steps = [_Step(0, _result_doc(evidence_complete=True))]

    result = _run_block(_procedure_block(), steps, tmp_path, earlier)

    kept = {name: result.files[name] for name in earlier}
    assert kept == earlier, "a restart must not overwrite the earlier evidence"
    assert result.files["vk-watch-2.status"].strip() == "0", "the restart is number 2"
    assert result.outcome.get("vk_run") == "2", "the report must name the restart"


def test_host_configuration_failure_creates_no_credentials(tmp_path: Path) -> None:
    """Exit 2 with ``host_config_missing`` writes nothing under the home."""
    steps, _, _, _ = CASES["host configuration missing"]

    result = _run_block(_procedure_block(), steps, tmp_path)

    assert result.home_files == [], "the block must not create credentials or config"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the block must go straight to the fallbacks"
    )


def _without_retry(block: str) -> str:
    """Return ``block`` with its ``no_required_checks`` rerun removed."""
    mutated = re.sub(
        r'^ *if \[ "\$vk_status" -eq 5 \].*?no_required_checks.*?^ *fi\n',
        "",
        block,
        flags=re.M | re.S,
    )
    assert mutated != block, "the retry must be recognizable in the block"
    return mutated


def _without_errexit_guard(block: str) -> str:
    """Return ``block`` with the ``|| vk_status=$?`` capture removed."""
    mutated = block.replace("|| vk_status=$?", "")
    assert mutated != block, "the errexit guard must be recognizable in the block"
    return mutated


def test_negative_control_retry_removal_is_detected(tmp_path: Path) -> None:
    """A block without the rerun fails the retry assertion."""
    result = _run_block(_without_retry(_procedure_block()), RETRY_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="rerun the watch once"):
        _assert_retry_keeps_first_diagnostic(result)


def test_negative_control_errexit_guard_removal_is_detected(tmp_path: Path) -> None:
    """A block without the guard fails the errexit assertion."""
    result = _run_block(_without_errexit_guard(_procedure_block()), ERREXIT_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="must not end the shell"):
        _assert_status_survives_errexit(result)


# The budget the block derives from its caller's deadline.


def _passing() -> list[_Step]:
    """Return one successful watch."""
    return [_Step(0, _result_doc(evidence_complete=True))]


@pytest.mark.parametrize(
    ("left", "expected"),
    [(1, 1), (90, 90), (601, 601), (86400, 86400)],
    ids=("one-second", "short", "ten-minutes", "exactly-24h"),
)
def test_the_timeout_is_the_time_left_to_the_deadline(
    left: int, expected: int, tmp_path: Path
) -> None:
    """The watch gets what remains, in seconds, which ``vk`` accepts."""
    result = _run_block(
        _procedure_block(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.calls == [_args(required=True, seconds=expected)], (
        "the timeout must be the time left"
    )


@pytest.mark.parametrize("left", [86401, 10**7, 10**11])
def test_a_deadline_beyond_24_hours_is_capped(left: int, tmp_path: Path) -> None:
    """``vk watch`` accepts at most 24 hours, so the block never asks for more."""
    result = _run_block(
        _procedure_block(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.calls == [_args(required=True, seconds=MAX_TIMEOUT)], (
        "the timeout must stop at 24 hours"
    )


@pytest.mark.parametrize("left", [0, -1, -3600], ids=("now", "past", "long-past"))
def test_an_expired_budget_starts_no_watch(left: int, tmp_path: Path) -> None:
    """With no time left the block reports the gap and calls ``vk`` not at all."""
    result = _run_block(
        _procedure_block(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.returncode == 0, "the block must reach its report under bash -e"
    assert result.calls == [], "no watch may start without time"
    assert result.outcome.get("vk_outcome") == "no-budget", result.stdout
    assert result.outcome.get("vk_status") == "none", "no invocation has a status"
    assert result.outcome.get("vk_run") == "0", "no invocation was numbered"
    assert result.files == {}, "nothing is recorded for a watch that never started"


def test_the_budget_used_up_before_the_retry_stops_the_retry(tmp_path: Path) -> None:
    """The first watch uses the time; the rerun must not start on none."""
    steps = [_Step(5, err=_diagnostic("no_required_checks", 5))]

    result = _run_block(
        _procedure_block(),
        steps,
        tmp_path,
        deadline=str(NOW + 600),
        clock=(NOW, NOW + 600),
    )

    assert result.calls == [_args(required=True, seconds=600)], "no rerun without time"
    assert result.outcome.get("vk_outcome") == "no-budget", result.stdout
    assert result.outcome.get("vk_status") == "5", "the first watch's status is kept"
    assert result.outcome.get("vk_run") == "1", "the report names the last invocation"
    assert "no_required_checks" in result.files["vk-watch-1.err"], "evidence kept"


def test_the_retry_gets_only_the_time_still_left(tmp_path: Path) -> None:
    """The rerun's timeout is worked out again, after the first watch."""
    steps = [
        _Step(5, err=_diagnostic("no_required_checks", 5)),
        _Step(0, _result_doc(evidence_complete=True)),
    ]

    result = _run_block(
        _procedure_block(),
        steps,
        tmp_path,
        deadline=str(NOW + 600),
        clock=(NOW, NOW + 250),
    )

    assert result.calls == [
        _args(required=True, seconds=600),
        _args(required=False, seconds=350),
    ], "the rerun must use what is left, not the first timeout"


@pytest.mark.parametrize(
    "deadline",
    [None, "", "abc", "-5", "1.5", "600s", "1e9", " 600", "9" * 40],
    ids=("missing", "empty", "word", "negative", "fraction", "unit", "exponent",
         "space", "overlong"),
)
def test_a_missing_or_malformed_deadline_fails_without_waiting(
    deadline: str | None, tmp_path: Path
) -> None:
    """The block names the problem and never calls ``vk``, so nothing can hang."""
    result = _run_block(_procedure_block(), _passing(), tmp_path, deadline=deadline)

    assert result.calls == [], "no watch may start without a usable deadline"
    assert result.outcome.get("vk_outcome") == "bad-input", result.stdout
    assert "vk_deadline" in result.stderr, "the message must name the variable"
    assert result.files == {}, "nothing is recorded for a watch that never started"


# Whatever an earlier run left, a new run takes a new number.

_EARLIER = st.sets(
    st.tuples(st.integers(1, 5), st.sampled_from(["json", "err", "status", "live.json", "live.err"]))
)


@settings(max_examples=40, deadline=None)
@given(files=_EARLIER)
def test_a_new_run_never_overwrites_earlier_evidence(
    files: set[tuple[int, str]],
) -> None:
    """Any mix of earlier run files survives, and the new run numbers after them."""
    earlier = {f"vk-watch-{n}.{ext}": f"earlier {n} {ext}\n" for n, ext in files}
    expected_run = max((n for n, _ in files), default=0) + 1

    with tempfile.TemporaryDirectory() as directory:
        result = _run_block(
            _procedure_block(), _passing(), Path(directory), earlier
        )

    assert {name: result.files[name] for name in earlier} == earlier, (
        "an earlier file changed"
    )
    new = sorted(set(result.files) - set(earlier))
    assert new == [f"vk-watch-{expected_run}.{ext}" for ext in ("err", "json", "live.err", "live.json", "status")], (
        "the new run must write its files under the next number"
    )
    assert result.outcome.get("vk_run") == str(expected_run), "the report names it"


_STEP_CODES = st.sampled_from(
    [(5, "no_required_checks"), (5, "requirements_unavailable"), (3, "access_denied"),
     (0, ""), (1, ""), (8, "timeout")]
)


@settings(max_examples=40, deadline=None)
@given(script=st.lists(_STEP_CODES, min_size=1, max_size=4))
def test_the_retry_happens_at_most_once_whatever_vk_reports(
    script: list[tuple[int, str]],
) -> None:
    """The rerun without ``--required`` is taken once, and only after a first miss."""
    steps = [
        _Step(rc, _result_doc(evidence_complete=True) if rc in (0, 1) else "",
              _diagnostic(code, rc) if code else "")
        for rc, code in script
    ]

    with tempfile.TemporaryDirectory() as directory:
        result = _run_block(_procedure_block(), steps, Path(directory))

    assert len(result.calls) <= 2, "the block must not rerun more than once"
    assert result.calls[0] == REQUIRED_ARGS, "the first watch waits for required checks"
    if len(result.calls) == 2:
        assert script[0] == (5, "no_required_checks"), "only that diagnostic reruns"
        assert result.calls[1] == PLAIN_ARGS, "the rerun drops --required"


# A pass is the candidate's only if the PR still has the candidate's head and base.

_GH_ARGS = f"pr view {PR_URL} --json headRefOid,baseRefOid"
_MOVED = "f" * 40


def test_a_pass_is_checked_against_the_live_head_and_base(tmp_path: Path) -> None:
    """The matching live identity leaves the pass standing, with its evidence."""
    result = _run_block(_procedure_block(), _passing(), tmp_path)

    assert result.gh_calls == [_GH_ARGS], "one live read must follow the pass"
    assert result.outcome.get("vk_outcome") == "pass", result.stdout
    assert json.loads(result.files["vk-watch-1.live.json"])["baseRefOid"] == BASE_SHA, (
        "the live read must be kept as evidence"
    )


@pytest.mark.parametrize(
    "live",
    [_live(head=_MOVED), _live(base=_MOVED), _live(head=_MOVED, base=_MOVED)],
    ids=("head-moved", "base-moved", "both-moved"),
)
def test_a_pass_for_a_moved_head_or_base_is_superseded(
    live: _Step, tmp_path: Path
) -> None:
    """A changed live head or base means the pass belongs to an older candidate."""
    result = _run_block(_procedure_block(), _passing(), tmp_path, live=live)

    assert result.outcome.get("vk_outcome") == "superseded", result.stdout
    assert result.outcome.get("vk_status") == "0", "vk's own status is still kept"


def test_an_incomplete_pass_for_a_moved_base_is_superseded(tmp_path: Path) -> None:
    """Supersession outranks an incomplete pass: the candidate has changed."""
    steps = [_Step(0, _result_doc(evidence_complete=False))]

    result = _run_block(
        _procedure_block(), steps, tmp_path, live=_live(base=_MOVED)
    )

    assert result.outcome.get("vk_outcome") == "superseded", result.stdout


@pytest.mark.parametrize(
    "live",
    [_Step(1, "", "boom"), _Step(0, ""), _Step(0, "{}"), _Step(0, '{"headRefOid": "%s"}' % HEAD_SHA)],
    ids=("gh-fails", "empty", "no-fields", "no-base"),
)
def test_a_pass_whose_identity_cannot_be_read_is_incomplete(
    live: _Step, tmp_path: Path
) -> None:
    """With no live identity the pass cannot be claimed for the candidate."""
    result = _run_block(_procedure_block(), _passing(), tmp_path, live=live)

    assert result.returncode == 0, "an unreadable identity must not end the shell"
    assert result.outcome.get("vk_outcome") == "pass-incomplete", result.stdout


def test_a_retried_watch_is_checked_once_after_the_retry(tmp_path: Path) -> None:
    """The rerun's pass gets the live check, numbered with the rerun."""
    result = _run_block(
        _procedure_block(), RETRY_STEPS, tmp_path, live=_live(base=_MOVED)
    )

    assert result.gh_calls == [_GH_ARGS], "one live read, after the last watch"
    assert "vk-watch-2.live.json" in result.files, "the read belongs to the rerun"
    assert result.outcome.get("vk_outcome") == "superseded", result.stdout


@pytest.mark.parametrize("case", ["checks failed", "timeout", "superseded", "authentication"])
def test_only_a_pass_reads_the_live_identity(case: str, tmp_path: Path) -> None:
    """Other outcomes make no pass claim, so they make no live read."""
    steps, outcome, _, _ = CASES[case]

    result = _run_block(_procedure_block(), steps, tmp_path)

    assert result.gh_calls == [], f"{case}: no live read is needed"
    assert result.outcome.get("vk_outcome") == outcome, f"{case}: outcome unchanged"


@pytest.mark.parametrize(
    "base",
    [None, "", "abc", BASE_SHA.upper(), BASE_SHA[:-1], BASE_SHA + "0", " " + BASE_SHA],
    ids=("missing", "empty", "short-word", "upper-case", "39-chars", "41-chars", "space"),
)
def test_a_missing_or_malformed_base_fails_without_a_watch(
    base: str | None, tmp_path: Path
) -> None:
    """The base is an input the block cannot invent, so it starts nothing without it."""
    result = _run_block(_procedure_block(), _passing(), tmp_path, base=base)

    assert result.calls == [], "no watch may start without a base"
    assert result.outcome.get("vk_outcome") == "bad-input", result.stdout
    assert "base_sha" in result.stderr, "the message must name the variable"
