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
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ROOT / "skills/pr-babysitting/references/operations.md"
HEAD_SHA = "0123456789abcdef0123456789abcdef01234567"
PR_URL = "https://github.com/OWNER/REPO/pull/7"
REQUIRED_ARGS = (
    f"watch --required --expect-head {HEAD_SHA} --timeout 45m --json {PR_URL}"
)
PLAIN_ARGS = f"watch --expect-head {HEAD_SHA} --timeout 45m --json {PR_URL}"

STUB = """#!/bin/bash
n=$(( $(cat "$VK_STUB_DIR/count" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$VK_STUB_DIR/count"
echo "$*" >>"$VK_STUB_DIR/calls"
[ -f "$VK_STUB_DIR/$n.out" ] && cat "$VK_STUB_DIR/$n.out"
[ -f "$VK_STUB_DIR/$n.err" ] && cat "$VK_STUB_DIR/$n.err" >&2
exit "$(cat "$VK_STUB_DIR/$n.rc")"
"""

pytestmark = pytest.mark.skipif(
    shutil.which("jq") is None, reason="jq is required by the documented procedure"
)


def procedure_block() -> str:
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
class Step:
    """One scripted ``vk`` call."""

    rc: int
    out: str = ""
    err: str = ""


@dataclass
class Result:
    """What running the block left behind."""

    stdout: str
    returncode: int
    calls: list[str]
    files: dict[str, str]
    home_files: list[str]
    outcome: dict[str, str] = field(default_factory=dict)


def diagnostic(code: str, exit_code: int) -> str:
    """Return one stderr diagnostic line as ``vk`` writes it."""
    return json.dumps(
        {"kind": "vk.watch.diagnostic", "code": code, "exit_code": exit_code}
    )


def result_doc(**fields: object) -> str:
    """Return one stdout result document."""
    return json.dumps({"kind": "vk.watch.result", "verdict": "satisfied", **fields})


def run_block(
    block: str,
    steps: list[Step],
    tmp_path: Path,
    earlier: dict[str, str] | None = None,
) -> Result:
    """Execute ``block`` under ``bash -e`` with the stub ``vk`` on ``PATH``.

    ``earlier`` names evidence files that a previous run of the block left.
    """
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
    return Result(
        stdout=done.stdout,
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
        [Step(0, result_doc(evidence_complete=True, requirements_complete=True))],
        "pass", "0", [REQUIRED_ARGS],
    ),
    "pass without requirements_complete": (
        [Step(0, result_doc(evidence_complete=True))],
        "pass", "0", [REQUIRED_ARGS],
    ),
    "pass with evidence incomplete": (
        [Step(0, result_doc(evidence_complete=False, requirements_complete=True))],
        "pass-incomplete", "0", [REQUIRED_ARGS],
    ),
    "pass with requirements incomplete": (
        [Step(0, result_doc(evidence_complete=True, requirements_complete=False))],
        "pass-incomplete", "0", [REQUIRED_ARGS],
    ),
    "checks failed": (
        [Step(1, result_doc(verdict="failed", evidence_complete=True))],
        "failed", "1", [REQUIRED_ARGS],
    ),
    "host configuration missing": (
        [Step(2, err=diagnostic("host_config_missing", 2))],
        "fallback", "2", [REQUIRED_ARGS],
    ),
    "other usage error": (
        [Step(2, err=diagnostic("invalid_option", 2))],
        "usage", "2", [REQUIRED_ARGS],
    ),
    "authentication": (
        [Step(3, err=diagnostic("access_denied", 3))],
        "fallback", "3", [REQUIRED_ARGS],
    ),
    "superseded": (
        [Step(4, err=diagnostic("head_superseded", 4))],
        "superseded", "4", [REQUIRED_ARGS],
    ),
    "observation unavailable": (
        [Step(5, err=diagnostic("requirements_unavailable", 5))],
        "fallback", "5", [REQUIRED_ARGS],
    ),
    "timeout": (
        [Step(8, err=diagnostic("timeout", 8))],
        "timeout", "8", [REQUIRED_ARGS],
    ),
    "interrupted": ([Step(130)], "interrupted", "130", [REQUIRED_ARGS]),
    "unlisted status": ([Step(7)], "unexpected", "7", [REQUIRED_ARGS]),
    "no required checks, retry passes": (
        [
            Step(5, err=diagnostic("no_required_checks", 5)),
            Step(0, result_doc(evidence_complete=True)),
        ],
        "pass", "0", [REQUIRED_ARGS, PLAIN_ARGS],
    ),
    "no required checks, retry fails": (
        [
            Step(5, err=diagnostic("no_required_checks", 5)),
            Step(1, result_doc(verdict="failed", evidence_complete=True)),
        ],
        "failed", "1", [REQUIRED_ARGS, PLAIN_ARGS],
    ),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_outcome_status_and_vk_calls(case: str, tmp_path: Path) -> None:
    """Each documented exit is reported, with the documented ``vk`` calls."""
    steps, outcome, status, calls = CASES[case]

    result = run_block(procedure_block(), steps, tmp_path)

    assert result.returncode == 0, f"the block must finish under bash -e: {result.stdout}"
    assert result.outcome.get("vk_outcome") == outcome, f"{case}: wrong outcome"
    assert result.outcome.get("vk_status") == status, f"{case}: wrong final status"
    assert result.calls == calls, f"{case}: wrong vk calls"
    assert result.outcome.get("vk_run") == str(len(calls)), f"{case}: wrong run number"


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_invocation_keeps_its_own_files(case: str, tmp_path: Path) -> None:
    """Stdout, stderr and status are kept apart for every invocation."""
    steps, _, _, calls = CASES[case]

    result = run_block(procedure_block(), steps, tmp_path)

    expected = {
        f"vk-watch-{n}.{ext}" for n in range(1, len(calls) + 1) for ext in ("json", "err", "status")
    }
    assert set(result.files) == expected, f"{case}: evidence files differ"
    for number, step in enumerate(steps, start=1):
        prefix = f"vk-watch-{number}"
        assert result.files[f"{prefix}.json"] == step.out, f"{case}: stdout {number}"
        assert result.files[f"{prefix}.err"] == step.err, f"{case}: stderr {number}"
        assert result.files[f"{prefix}.status"].strip() == str(step.rc), (
            f"{case}: status {number}"
        )


def assert_retry_keeps_first_diagnostic(result: Result) -> None:
    """Require the rerun, with the first diagnostic kept beside the second."""
    assert len(result.calls) == 2, "no_required_checks must rerun the watch once"
    assert result.calls[1] == PLAIN_ARGS, "the rerun must drop --required"
    assert "no_required_checks" in result.files["vk-watch-1.err"], (
        "the rerun must not overwrite the first diagnostic"
    )


def assert_status_survives_errexit(result: Result) -> None:
    """Require a non-zero ``vk`` exit to reach the reporting line under -e."""
    assert result.returncode == 0, "a non-zero vk exit must not end the shell"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the fallback must be reported after a non-zero exit"
    )


RETRY_STEPS = [
    Step(5, err=diagnostic("no_required_checks", 5)),
    Step(0, result_doc(evidence_complete=True)),
]
ERREXIT_STEPS = [Step(3, err=diagnostic("access_denied", 3))]


def test_the_retry_reruns_once_and_keeps_the_first_diagnostic(tmp_path: Path) -> None:
    """The documented block reruns without ``--required`` exactly once."""
    assert_retry_keeps_first_diagnostic(
        run_block(procedure_block(), RETRY_STEPS, tmp_path)
    )


def test_a_failing_vk_does_not_end_the_shell_under_errexit(tmp_path: Path) -> None:
    """The documented block reaches its report after exit 3 under ``bash -e``."""
    assert_status_survives_errexit(
        run_block(procedure_block(), ERREXIT_STEPS, tmp_path)
    )


def test_a_second_no_required_checks_is_not_retried_again(tmp_path: Path) -> None:
    """The rerun happens once, whatever the rerun reports."""
    steps = [Step(5, err=diagnostic("no_required_checks", 5))] * 2

    result = run_block(procedure_block(), steps, tmp_path)

    assert len(result.calls) == 2, "the rerun must not itself be rerun"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "a rerun that still exits 5 must report the fallback"
    )


def test_running_the_block_again_keeps_the_earlier_evidence(tmp_path: Path) -> None:
    """A restart after a timeout numbers its files after the earlier ones."""
    earlier = {
        "vk-watch-1.json": "",
        "vk-watch-1.err": diagnostic("timeout", 8),
        "vk-watch-1.status": "8\n",
    }
    steps = [Step(0, result_doc(evidence_complete=True))]

    result = run_block(procedure_block(), steps, tmp_path, earlier)

    kept = {name: result.files[name] for name in earlier}
    assert kept == earlier, "a restart must not overwrite the earlier evidence"
    assert result.files["vk-watch-2.status"].strip() == "0", "the restart is number 2"
    assert result.outcome.get("vk_run") == "2", "the report must name the restart"


def test_host_configuration_failure_creates_no_credentials(tmp_path: Path) -> None:
    """Exit 2 with ``host_config_missing`` writes nothing under the home."""
    steps, _, _, _ = CASES["host configuration missing"]

    result = run_block(procedure_block(), steps, tmp_path)

    assert result.home_files == [], "the block must not create credentials or config"
    assert result.outcome.get("vk_outcome") == "fallback", (
        "the block must go straight to the fallbacks"
    )


def without_retry(block: str) -> str:
    """Return ``block`` with its ``no_required_checks`` rerun removed."""
    mutated = re.sub(r"^if .*no_required_checks.*?^fi\n", "", block, flags=re.M | re.S)
    assert mutated != block, "the retry must be recognizable in the block"
    return mutated


def without_errexit_guard(block: str) -> str:
    """Return ``block`` with the ``|| vk_status=$?`` capture removed."""
    mutated = block.replace("|| vk_status=$?", "")
    assert mutated != block, "the errexit guard must be recognizable in the block"
    return mutated


def test_negative_control_retry_removal_is_detected(tmp_path: Path) -> None:
    """A block without the rerun fails the retry assertion."""
    result = run_block(without_retry(procedure_block()), RETRY_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="rerun the watch once"):
        assert_retry_keeps_first_diagnostic(result)


def test_negative_control_errexit_guard_removal_is_detected(tmp_path: Path) -> None:
    """A block without the guard fails the errexit assertion."""
    result = run_block(without_errexit_guard(procedure_block()), ERREXIT_STEPS, tmp_path)

    with pytest.raises(AssertionError, match="must not end the shell"):
        assert_status_survives_errexit(result)
