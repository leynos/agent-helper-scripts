"""Check option-like values at the notdeadyet wrapper boundary.

A real child process proves invalid intervals reach observer fallback.
"""

import os
import subprocess
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


@pytest.mark.parametrize("interval", ["-inf", "-bad", "-1e-3"])
def test_dash_prefixed_interval_uses_verbose_fallback(
    tmp_path: Path, interval: str
) -> None:
    """An invalid negative value reaches interval validation and its fallback."""
    environment = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "RUSTC_HEARTBEAT_SECS": interval,
        "RUSTC_HEARTBEAT_VERBOSE": "1",
    }
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "sleep .3; printf output"],
        capture_output=True,
        check=True,
        env=environment,
        timeout=10,
    )
    stderr = result.stderr.decode()
    assert "invalid interval, using 45 seconds" in stderr
    assert "observer unavailable" not in stderr
