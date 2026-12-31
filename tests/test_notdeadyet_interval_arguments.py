"""Check option-like values at the notdeadyet wrapper boundary.

A real child process proves invalid intervals reach observer fallback.
"""

import os
import select
import signal
import subprocess
import time
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def _read_until(stream, marker: bytes, timeout: float) -> bytes:
    """Read bounded stderr chunks until one complete notice arrives."""
    observed = bytearray()
    deadline = time.monotonic() + timeout
    while marker not in observed:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"did not receive {marker!r} before timeout"
        ready, _, _ = select.select([stream], [], [], remaining)
        assert ready, f"did not receive {marker!r} before timeout"
        chunk = os.read(stream.fileno(), 4096)
        assert chunk, f"stderr closed before receiving {marker!r}"
        observed.extend(chunk)
    return bytes(observed)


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
    fallback = b"invalid interval, using 45 seconds"
    with subprocess.Popen(
        [WRAPPER, "bash", "-c", "IFS= read -r _; printf output"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        start_new_session=True,
    ) as child:
        assert child.stdin is not None, "compiler input barrier was not available"
        assert child.stderr is not None, "observer diagnostics were not captured"
        try:
            observed = _read_until(child.stderr, fallback, timeout=10)
            stdout, stderr = child.communicate(input=b"continue\n", timeout=5)
            observed += stderr
            assert child.returncode == 0, (
                "compiler status changed after the fallback notice"
            )
            assert stdout == b"output", (
                "compiler output changed after the fallback notice"
            )
            assert fallback in observed, (
                "the invalid interval fallback notice was not captured"
            )
            assert b"observer unavailable" not in observed, (
                "interval fallback disabled the observer"
            )
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
