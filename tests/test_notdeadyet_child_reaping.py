"""Exercise compiler child reaping with the diagnostic relay enabled."""

import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def test_compiler_waitpid_does_not_wait_for_the_diagnostic_relay() -> None:
    """An all-children wait returns when no relay child is attached."""
    code = """
import os
try:
    os.waitpid(-1, 0)
except ChildProcessError:
    print("no-children", flush=True)
else:
    print("child-reaped", flush=True)
"""
    child = subprocess.Popen(
        [WRAPPER, sys.executable, "-c", code],
        env={"PATH": os.environ["PATH"], "RUSTC_HEARTBEAT_SECS": "0.1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = child.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.communicate(timeout=5)
        pytest.fail("compiler waitpid(-1, 0) deadlocked with its diagnostic relay")

    assert child.returncode == 0, stderr
    assert stdout == b"no-children\n", "the compiler has no relay child to reap"
