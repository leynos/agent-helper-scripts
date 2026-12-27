"""Compare standalone notdeadyet pulses with the Buildlimits heartbeat.

The opt-in cases use ``BUILDLIMITS_CONTRACT_PYTHON`` to reach a sibling
Buildlimits checkout and skip when that variable is unset. They check the
shared active-event contract without making Buildlimits a runtime dependency.
"""

import json
import os
import re
import subprocess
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
        assert line.startswith("[rustc-heartbeat]")
        assert "shared_probe" in line and "still compiling" in line
        assert "[build-limits]" not in line
        match = re.search(r"(?:elapsed=|after )(\d+)s", line)
        assert match, line
        elapsed.append(int(match[1]))
    assert elapsed == sorted(elapsed)
    return elapsed


@pytest.mark.parametrize("interval", ["0.1", "0.01", "nan", "inf", "-1", "invalid"])
def test_shared_active_progress_contract(interval: str) -> None:
    """Both participants retain active-only semantics and safe interval fallback."""
    assert SIBLING_PYTHON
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
        text=True,
        check=False,
        timeout=15,
    )
    assert observed.returncode == 7
    lines = observed.stderr.splitlines()
    if expected["interval"] == 0.1:
        assert len(expected["lines"]) == 3
        assert len(lines) >= 3
        assert _elapsed(expected["lines"])[-1] == 1
        assert _elapsed(lines)[-1] >= 1
        assert all(
            re.search(r"at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", line) for line in lines
        )
    else:
        assert expected["interval"] == 45
        assert expected["lines"] == lines == []
