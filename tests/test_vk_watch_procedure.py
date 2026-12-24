"""Run the ``scrutineer-vk-watch`` script against a stub ``vk``.

The script is the ``vk watch`` wait that
``skills/pr-babysitting/references/operations.md`` describes under ``Prefer `vk
watch```. A stub ``vk`` first on ``PATH`` records each call's arguments and
replays a scripted stdout, stderr and exit status.

The script's last line reports ``vk_outcome``, ``vk_status`` and ``vk_run``;
choosing between Event Streams and polling stays with the agent. Negative
controls remove the retry and the ``|| vk_status=$?`` capture from a copy of the
script and require the matching assertion to fail, so neither feature can
quietly disappear. Nothing here reaches GitHub or the network.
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
SCRIPTS = ROOT / "agents/scripts"
SCRIPT = SCRIPTS / "scrutineer-vk-watch"
HEAD_SHA = "0123456789abcdef0123456789abcdef01234567"
BASE_SHA = "89abcdef0123456789abcdef0123456789abcdef"
PR_URL = "https://github.com/OWNER/REPO/pull/7"
#: The stub clock's first reading, and the budget most tests give the script.
NOW = 1_700_000_000
BUDGET = 2700
MAX_TIMEOUT = 86400


def _args(*, required: bool, seconds: int = BUDGET) -> str:
    """Return the ``vk`` arguments the script must pass for ``seconds`` left."""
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
[ -f "$VK_STUB_DIR/gh.sleep" ] && sleep "$(cat "$VK_STUB_DIR/gh.sleep")"
[ -f "$VK_STUB_DIR/gh.out" ] && cat "$VK_STUB_DIR/gh.out"
exit "$(cat "$VK_STUB_DIR/gh.rc")"
"""

# A date that reads ``+%s`` from a script, one line per call, so a test can
# move the clock between the script's budget checks.
CLOCK = """#!/bin/bash
[ "$*" = "+%s" ] || exec /bin/date "$@"
n=$(( $(cat "$VK_STUB_DIR/clock.n" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$VK_STUB_DIR/clock.n"
line=$(sed -n "${n}p" "$VK_STUB_DIR/clock")
echo "${line:-$(tail -n 1 "$VK_STUB_DIR/clock")}"
"""

pytestmark = pytest.mark.skipif(
    shutil.which("jq") is None or shutil.which("timeout") is None,
    reason="jq and timeout are required by the script",
)


def _script_text() -> str:
    """Return the shipped script."""
    return SCRIPT.read_text(encoding="utf-8")


@dataclass
class _Step:
    """One scripted ``vk`` call."""

    rc: int
    out: str = ""
    err: str = ""


@dataclass
class _Result:
    """What running the script left behind."""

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


def _executable(path: Path, text: str) -> Path:
    """Write ``text`` to ``path`` and make it executable."""
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


@dataclass(frozen=True)
class _Inputs:
    """What one run is given besides the scripted ``vk`` calls."""

    earlier: dict[str, str] = field(default_factory=dict)
    deadline: str | None = str(NOW + BUDGET)
    clock: tuple[int, ...] = (NOW,)
    base: str | None = BASE_SHA
    live: _Step = field(default_factory=lambda: _live())
    live_delay: int = 0


def _write_stubs(tmp_path: Path, steps: list[_Step], inputs: _Inputs) -> None:
    """Write the stub ``vk``, ``gh`` and ``date`` with their scripted replies."""
    stub_dir = tmp_path / "stub"
    _executable(tmp_path / "bin" / "vk", STUB)
    _executable(tmp_path / "bin" / "gh", GH)
    _executable(tmp_path / "bin" / "date", CLOCK)
    if inputs.live_delay:
        (stub_dir / "gh.sleep").write_text(str(inputs.live_delay), encoding="utf-8")
    (stub_dir / "gh.rc").write_text(str(inputs.live.rc), encoding="utf-8")
    (stub_dir / "gh.out").write_text(inputs.live.out, encoding="utf-8")
    (stub_dir / "clock").write_text(
        "".join(f"{reading}\n" for reading in inputs.clock), encoding="utf-8"
    )
    for number, step in enumerate(steps, start=1):
        (stub_dir / f"{number}.rc").write_text(str(step.rc), encoding="utf-8")
        (stub_dir / f"{number}.out").write_text(step.out, encoding="utf-8")
        (stub_dir / f"{number}.err").write_text(step.err, encoding="utf-8")


def _install_copy(directory: Path, script: str) -> Path:
    """Install ``script`` beside its library and return its path."""
    directory.mkdir()
    for library in ("scrutineer-common", "scrutineer-rate-limit"):
        shutil.copy(SCRIPTS / library, directory)
    return _executable(directory / SCRIPT.name, script)


def _lines(path: Path) -> list[str]:
    """Return the lines a stub recorded, or none when it was never called."""
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _arguments(evidence: Path, inputs: _Inputs) -> list[str]:
    """Return the script's options, leaving out each input that is ``None``."""
    optional = {"--deadline": inputs.deadline, "--expected-base": inputs.base}
    given_options = [
        word
        for option, value in optional.items()
        if value is not None
        for word in (option, value)
    ]
    return [
        "--pr-url", PR_URL,
        "--expected-head", HEAD_SHA,
        "--bundle-dir", str(evidence),
        *given_options,
    ]


def _collect(tmp_path: Path, done: subprocess.CompletedProcess[str]) -> _Result:
    """Read back what the run printed, called and wrote."""
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    return _Result(
        stdout=done.stdout,
        gh_calls=_lines(tmp_path / "stub" / "gh-calls"),
        stderr=done.stderr,
        returncode=done.returncode,
        calls=_lines(tmp_path / "stub" / "calls"),
        files={
            path.name: path.read_text(encoding="utf-8")
            for path in sorted((tmp_path / "evidence").iterdir())
        },
        home_files=[str(p) for p in (tmp_path / "home").rglob("*")],
        outcome=dict(pair.split("=", 1) for pair in last.split() if "=" in pair),
    )


def _run_script(
    script: str, steps: list[_Step], tmp_path: Path, **overrides: object
) -> _Result:
    """Run ``script`` beside its library with a stub ``vk`` and clock."""
    inputs = _Inputs(**overrides)
    stub_dir, bin_dir, evidence, home = (
        tmp_path / name for name in ("stub", "bin", "evidence", "home")
    )
    for directory in (stub_dir, bin_dir, evidence, home):
        directory.mkdir()
    for name, content in inputs.earlier.items():
        (evidence / name).write_text(content, encoding="utf-8")
    _write_stubs(tmp_path, steps, inputs)
    done = subprocess.run(  # noqa: S603 - fixed test arguments.
        [
            str(_install_copy(tmp_path / "scripts", script)),
            *_arguments(evidence, inputs),
        ],
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "VK_STUB_DIR": str(stub_dir),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return _collect(tmp_path, done)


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

    result = _run_script(_script_text(), steps, tmp_path)

    assert result.returncode == 0, f"the script must finish cleanly: {result.stdout}"
    assert result.outcome.get("vk_outcome") == outcome, f"{case}: wrong outcome"
    assert result.outcome.get("vk_status") == status, f"{case}: wrong final status"
    assert result.calls == calls, f"{case}: wrong vk calls"
    assert result.outcome.get("vk_run") == str(len(calls)), f"{case}: wrong run number"


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_invocation_keeps_its_own_files(case: str, tmp_path: Path) -> None:
    """Stdout, stderr and status are kept apart for every invocation."""
    steps, _, _, calls = CASES[case]

    result = _run_script(_script_text(), steps, tmp_path)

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
    assert result.returncode == 0, "a non-zero vk exit must not end the script"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the fallback must be reported after a non-zero exit"
    )


RETRY_STEPS = [
    _Step(5, err=_diagnostic("no_required_checks", 5)),
    _Step(0, _result_doc(evidence_complete=True)),
]
ERREXIT_STEPS = [_Step(3, err=_diagnostic("access_denied", 3))]


def test_the_retry_reruns_once_and_keeps_the_first_diagnostic(tmp_path: Path) -> None:
    """The script reruns without ``--required`` exactly once."""
    _assert_retry_keeps_first_diagnostic(
        _run_script(_script_text(), RETRY_STEPS, tmp_path)
    )


def test_a_failing_vk_does_not_end_the_script_under_errexit(tmp_path: Path) -> None:
    """The script reaches its report after exit 3 under ``bash -e``."""
    _assert_status_survives_errexit(
        _run_script(_script_text(), ERREXIT_STEPS, tmp_path)
    )


def test_a_second_no_required_checks_is_not_retried_again(tmp_path: Path) -> None:
    """The rerun happens once, whatever the rerun reports."""
    steps = [_Step(5, err=_diagnostic("no_required_checks", 5))] * 2

    result = _run_script(_script_text(), steps, tmp_path)

    assert len(result.calls) == 2, "the rerun must not itself be rerun"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "a rerun that still exits 5 must report the fallback"
    )


def test_running_the_script_again_keeps_the_earlier_evidence(tmp_path: Path) -> None:
    """A restart after a timeout numbers its files after the earlier ones."""
    earlier = {
        "vk-watch-1.json": "",
        "vk-watch-1.err": _diagnostic("timeout", 8),
        "vk-watch-1.status": "8\n",
    }
    steps = [_Step(0, _result_doc(evidence_complete=True))]

    result = _run_script(_script_text(), steps, tmp_path, earlier=earlier)

    kept = {name: result.files[name] for name in earlier}
    assert kept == earlier, "a restart must not overwrite the earlier evidence"
    assert result.files["vk-watch-2.status"].strip() == "0", "the restart is number 2"
    assert result.outcome.get("vk_run") == "2", "the report must name the restart"


def test_host_configuration_failure_creates_no_credentials(tmp_path: Path) -> None:
    """Exit 2 with ``host_config_missing`` writes nothing under the home."""
    steps, _, _, _ = CASES["host configuration missing"]

    result = _run_script(_script_text(), steps, tmp_path)

    assert result.home_files == [], "the script must not create credentials or config"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the script must go straight to the fallbacks"
    )


def _without_retry(script: str) -> str:
    """Return ``block`` with its ``no_required_checks`` rerun removed."""
    mutated = re.sub(
        r'^ *if \[ "\$vk_status" -eq 5 \].*?no_required_checks.*?^ *fi\n',
        "",
        script,
        flags=re.M | re.S,
    )
    assert mutated != script, "the retry must be recognizable in the script"
    return mutated


def _without_errexit_guard(script: str) -> str:
    """Return ``block`` with the ``|| vk_status=$?`` capture removed."""
    mutated = script.replace("|| vk_status=$?", "")
    assert mutated != script, "the errexit guard must be recognizable in the script"
    return mutated


def test_negative_control_retry_removal_is_detected(tmp_path: Path) -> None:
    """A script without the rerun fails the retry assertion."""
    result = _run_script(_without_retry(_script_text()), RETRY_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="rerun the watch once"):
        _assert_retry_keeps_first_diagnostic(result)


def test_negative_control_errexit_guard_removal_is_detected(tmp_path: Path) -> None:
    """A script without the guard fails the errexit assertion."""
    result = _run_script(_without_errexit_guard(_script_text()), ERREXIT_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="must not end the script"):
        _assert_status_survives_errexit(result)


# The budget the script derives from its caller's deadline.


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
    result = _run_script(
        _script_text(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.calls == [_args(required=True, seconds=expected)], (
        "the timeout must be the time left"
    )


@pytest.mark.parametrize("left", [86401, 10**7, 10**11])
def test_a_deadline_beyond_24_hours_is_capped(left: int, tmp_path: Path) -> None:
    """``vk watch`` accepts at most 24 hours, so the script never asks for more."""
    result = _run_script(
        _script_text(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.calls == [_args(required=True, seconds=MAX_TIMEOUT)], (
        "the timeout must stop at 24 hours"
    )


@pytest.mark.parametrize("left", [0, -1, -3600], ids=("now", "past", "long-past"))
def test_an_expired_budget_starts_no_watch(left: int, tmp_path: Path) -> None:
    """With no time left the script reports the gap and calls ``vk`` not at all."""
    result = _run_script(
        _script_text(), _passing(), tmp_path, deadline=str(NOW + left)
    )

    assert result.returncode == 0, "the script must reach its report cleanly"
    assert result.calls == [], "no watch may start without time"
    assert result.outcome.get("vk_outcome") == "no-budget", result.stdout
    assert result.outcome.get("vk_status") == "none", "no invocation has a status"
    assert result.outcome.get("vk_run") == "0", "no invocation was numbered"
    assert result.files == {}, "nothing is recorded for a watch that never started"


def test_the_budget_used_up_before_the_retry_stops_the_retry(tmp_path: Path) -> None:
    """The first watch uses the time; the rerun must not start on none."""
    steps = [_Step(5, err=_diagnostic("no_required_checks", 5))]

    result = _run_script(
        _script_text(),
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

    result = _run_script(
        _script_text(),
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
    """The script names the problem and never calls ``vk``, so nothing can hang."""
    result = _run_script(_script_text(), _passing(), tmp_path, deadline=deadline)

    assert result.calls == [], "no watch may start without a usable deadline"
    assert result.returncode == 2, result.stderr
    assert "--deadline" in result.stderr, "the message must name the option"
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
        result = _run_script(
            _script_text(), _passing(), Path(directory), earlier=earlier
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
        result = _run_script(_script_text(), steps, Path(directory))

    assert len(result.calls) <= 2, "the script must not rerun more than once"
    assert result.calls[0] == REQUIRED_ARGS, "the first watch waits for required checks"
    if len(result.calls) == 2:
        assert script[0] == (5, "no_required_checks"), "only that diagnostic reruns"
        assert result.calls[1] == PLAIN_ARGS, "the rerun drops --required"


# A pass is the candidate's only if the PR still has the candidate's head and base.

_GH_ARGS = f"pr view {PR_URL} --json headRefOid,baseRefOid"
_MOVED = "f" * 40


def test_a_pass_is_checked_against_the_live_head_and_base(tmp_path: Path) -> None:
    """The matching live identity leaves the pass standing, with its evidence."""
    result = _run_script(_script_text(), _passing(), tmp_path)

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
    result = _run_script(_script_text(), _passing(), tmp_path, live=live)

    assert result.outcome.get("vk_outcome") == "superseded", result.stdout
    assert result.outcome.get("vk_status") == "0", "vk's own status is still kept"


def test_an_incomplete_pass_for_a_moved_base_is_superseded(tmp_path: Path) -> None:
    """Supersession outranks an incomplete pass: the candidate has changed."""
    steps = [_Step(0, _result_doc(evidence_complete=False))]

    result = _run_script(
        _script_text(), steps, tmp_path, live=_live(base=_MOVED)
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
    result = _run_script(_script_text(), _passing(), tmp_path, live=live)

    assert result.returncode == 0, "an unreadable identity must not end the script"
    assert result.outcome.get("vk_outcome") == "pass-incomplete", result.stdout


def test_a_retried_watch_is_checked_once_after_the_retry(tmp_path: Path) -> None:
    """The rerun's pass gets the live check, numbered with the rerun."""
    result = _run_script(
        _script_text(), RETRY_STEPS, tmp_path, live=_live(base=_MOVED)
    )

    assert result.gh_calls == [_GH_ARGS], "one live read, after the last watch"
    assert "vk-watch-2.live.json" in result.files, "the read belongs to the rerun"
    assert result.outcome.get("vk_outcome") == "superseded", result.stdout


@pytest.mark.parametrize("case", ["checks failed", "timeout", "superseded", "authentication"])
def test_only_a_pass_reads_the_live_identity(case: str, tmp_path: Path) -> None:
    """Other outcomes make no pass claim, so they make no live read."""
    steps, outcome, _, _ = CASES[case]

    result = _run_script(_script_text(), steps, tmp_path)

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
    """The base is an input the script cannot invent, so it starts nothing without it."""
    result = _run_script(_script_text(), _passing(), tmp_path, base=base)

    assert result.calls == [], "no watch may start without a base"
    assert result.returncode == 2, result.stderr
    assert "--expected-base" in result.stderr, "the message must name the option"


@pytest.mark.parametrize(
    ("used", "delay", "reads"),
    [(600, 0, 0), (599, 3, 1)],
    ids=("none-left", "one-second-left"),
)
def test_the_identity_read_stays_inside_the_budget(
    tmp_path: Path, used: int, delay: int, reads: int
) -> None:
    """A pass is incomplete when the deadline leaves no time to confirm it."""
    result = _run_script(
        _script_text(),
        _passing(),
        tmp_path,
        deadline=str(NOW + 600),
        clock=(NOW, NOW + used),
        live_delay=delay,
    )

    assert result.outcome.get("vk_outcome") == "pass-incomplete", result.stdout
    assert len(result.gh_calls) == reads, "no read may start without time"
