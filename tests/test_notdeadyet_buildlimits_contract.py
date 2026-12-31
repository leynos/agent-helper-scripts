"""Compare standalone notdeadyet pulses with the Buildlimits heartbeat.

The opt-in cases use ``BUILDLIMITS_CONTRACT_PYTHON`` to reach a sibling
Buildlimits checkout and skip when that variable is unset. They check the
shared active-event contract without making Buildlimits a runtime dependency.
"""

import json
import os
import re
import select
import signal
import subprocess
import time
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"
SIBLING_PYTHON = os.environ.get("BUILDLIMITS_CONTRACT_PYTHON")
pytestmark = pytest.mark.skipif(
    not SIBLING_PYTHON, reason="set BUILDLIMITS_CONTRACT_PYTHON to a sibling virtualenv"
)
SAMPLE = """
import json,sys
from buildlimits.adapter_progress import render
from buildlimits.heartbeat import Heartbeat
from buildlimits.heartbeat_config import heartbeat_seconds
interval = heartbeat_seconds({'RUSTC_HEARTBEAT_SECS': sys.argv[1]})
now = [0.0]
heartbeat = Heartbeat('shared_probe', interval, clock=lambda: now[0])
heartbeat.admitted()
lines = []
for moment in (0.0, 0.099, 0.101, 0.202, 1.303):
    now[0] = moment
    event = heartbeat.take_due_event()
    line = render(event) if event is not None else None
    if line is not None:
        lines.append(line)
print(json.dumps({'interval': interval, 'lines': lines}))
"""


def _elapsed(lines: list[str]) -> list[int]:
    """Check shared active semantics while permitting presentation differences."""
    elapsed = []
    for line in lines:
        assert line.startswith("[rustc-heartbeat]"), (
            f"unexpected standalone prefix: {line!r}"
        )
        assert "shared_probe" in line and "still compiling" in line, (
            f"missing active compiler identity: {line!r}"
        )
        assert "[build-limits]" not in line, (
            f"standalone output used the external-owner prefix: {line!r}"
        )
        match = re.search(r"(?:elapsed=|after )(\d+)s", line)
        assert match, f"progress line has no elapsed-seconds field: {line!r}"
        elapsed.append(int(match[1]))
    assert elapsed == sorted(elapsed), "standalone elapsed estimates moved backwards"
    return elapsed


def _run_active_contract(env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    """Hold an active compiler until bounded output has three pulses and one second."""
    command = [
        WRAPPER,
        "bash",
        "-c",
        "IFS= read -r _; exit 7",
        "compiler",
        "--crate-name",
        "shared_probe",
    ]
    deadline = time.monotonic() + 15
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    ) as child:
        assert child.stdin is not None, (
            "active compiler input barrier was not available"
        )
        assert child.stderr is not None, "standalone heartbeat output was not captured"
        stderr = bytearray()
        try:
            while True:
                lines = bytes(stderr).split(b"\n")[:-1]
                pulses = [line.decode() for line in lines if b"still compiling" in line]
                elapsed = _elapsed(pulses)
                if len(elapsed) >= 3 and max(elapsed, default=0) >= 1:
                    break
                remaining = deadline - time.monotonic()
                assert remaining > 0, (
                    "compiler did not emit three pulses including one elapsed second"
                )
                ready, _, _ = select.select([child.stderr], [], [], remaining)
                assert ready, (
                    "compiler did not emit three pulses including one elapsed second"
                )
                chunk = os.read(child.stderr.fileno(), 4096)
                assert chunk, "observer closed before the active-pulse condition"
                stderr.extend(chunk)
            stdout, trailing_stderr = child.communicate(input=b"continue\n", timeout=5)
            stderr.extend(trailing_stderr)
            return subprocess.CompletedProcess(
                command, child.returncode, stdout, bytes(stderr)
            )
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)


@pytest.mark.parametrize("interval", ["0.1", "0.01", "nan", "inf", "-1", "invalid"])
def test_shared_active_progress_contract(interval: str) -> None:
    """Both participants retain active-only semantics and safe interval fallback."""
    assert SIBLING_PYTHON, (
        "the skip marker should require a configured Buildlimits interpreter"
    )
    reference = subprocess.run(
        [SIBLING_PYTHON, "-c", SAMPLE, interval],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    expected = json.loads(reference.stdout)
    env = {
        "PATH": os.environ["PATH"],
        "RUSTC_HEARTBEAT_SECS": interval,
    }
    if expected["interval"] == 0.1:
        observed = _run_active_contract(env)
    else:
        observed = subprocess.run(
            [
                WRAPPER,
                "bash",
                "-c",
                "sleep 1.4; exit 7",
                "compiler",
                "--crate-name",
                "shared_probe",
            ],
            env=env,
            capture_output=True,
            check=False,
            timeout=15,
        )
    assert observed.returncode == 7, (
        "compiler exit status changed across the progress contract"
    )
    lines = [line.decode() for line in observed.stderr.splitlines()]
    if expected["interval"] == 0.1:
        assert len(expected["lines"]) == 3, (
            "Buildlimits reference did not produce three active pulses"
        )
        assert len(lines) >= 3, (
            "standalone observer produced fewer than three active pulses"
        )
        assert _elapsed(expected["lines"])[-1] == 1, (
            "Buildlimits reference did not reach one elapsed second"
        )
        assert _elapsed(lines)[-1] >= 1, (
            "standalone active pulse did not reach one elapsed second"
        )
        assert all(
            re.search(r"at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", line) for line in lines
        ), "standalone pulse timestamp did not use the shared UTC format"
    else:
        assert expected["interval"] == 45, (
            "invalid interval did not select the 45-second fallback"
        )
        assert expected["lines"] == lines == [], (
            "short fallback run emitted an unexpected pulse"
        )
