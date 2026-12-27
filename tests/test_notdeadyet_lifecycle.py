"""Process identity and inherited resources across compiler execution."""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def test_inherited_pipe_reaches_compiler() -> None:
    """A jobserver-style inherited descriptor remains available to the compiler."""
    read, write = os.pipe()
    try:
        os.write(write, b"token")
        code = "import os,sys; print(os.read(int(sys.argv[1]),5).decode())"
        result = subprocess.run(
            [WRAPPER, sys.executable, "-c", code, str(read)],
            pass_fds=(read,),
            capture_output=True,
            check=False,
            timeout=5,
            env={"PATH": os.environ["PATH"]},
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == b"token\n"
    finally:
        os.close(read)
        os.close(write)


def test_group_signal_is_delivered_once() -> None:
    """A counting compiler receives one delivery of a group cancellation."""
    code = """
import signal,time
count = [0]
def received(*_):
    count[0] += 1
signal.signal(signal.SIGTERM, received)
print('ready', flush=True)
time.sleep(.5)
print(count[0], flush=True)
"""
    with subprocess.Popen(
        [WRAPPER, sys.executable, "-c", code],
        env={"PATH": os.environ["PATH"]},
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stdout and child.stdout.readline() == b"ready\n"
        os.killpg(child.pid, signal.SIGTERM)
        out, err = child.communicate(timeout=5)
        assert child.returncode == 0, err
        assert out == b"1\n"


def test_compiler_retains_the_wrapper_pid() -> None:
    """Startup cancellation continues to target the sole compiler process."""
    with subprocess.Popen(
        [WRAPPER, sys.executable, "-c", "import os; print(os.getpid())"],
        env={"PATH": os.environ["PATH"]},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        out, err = child.communicate(timeout=5)
        assert child.returncode == 0, err
        assert int(out) == child.pid


def test_early_cancellation_releases_observer_pipes() -> None:
    """Cancelling before compiler readiness leaves no monitor retaining pipes."""
    with subprocess.Popen(
        [WRAPPER, sys.executable, "-c", "import time; time.sleep(20)"],
        env={"PATH": os.environ["PATH"]},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        time.sleep(0.02)
        os.killpg(child.pid, signal.SIGTERM)
        child.communicate(timeout=5)
        assert child.returncode == -signal.SIGTERM


def test_compiler_can_wait_for_all_children() -> None:
    """The observer cannot become a child that the compiler waits to finish."""
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "wait; echo complete"],
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == b"complete\n"


@pytest.mark.parametrize(
    "restriction",
    [
        "if hasattr(os, 'pidfd_open'): del os.pidfd_open",
        "def unavailable(path): raise PermissionError()\nos.listdir = unavailable",
    ],
)
def test_missing_observer_support_disables_only_reporting(
    tmp_path: Path, restriction: str
) -> None:
    """A platform without observer support still executes the untouched compiler invocation."""
    shim = tmp_path / "python3"
    actual = shutil.which("python3")
    assert actual
    shim.write_text(
        f"#!{actual}\nimport os,sys\n"
        f"{restriction}\n"
        "code=sys.argv[2]; sys.argv=sys.argv[2:]; exec(code)\n"
    )
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_SECS": ".1"}
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "sleep .3; echo output; exit 7"],
        env=env,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 7
    assert result.stdout == b"output\n"
    assert result.stderr == b""


def test_observer_startup_failure_does_not_change_compilation(tmp_path: Path) -> None:
    """Optional observer and clock startup errors cannot prevent the compiler."""
    shim = tmp_path / "python3"
    shim.write_text("#!/bin/sh\nexit 1\n")
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "echo output; exit 7"],
        env=env,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 7
    assert result.stdout == b"output\n"


def test_failed_reporter_with_stalled_reader(tmp_path: Path) -> None:
    """Startup diagnostics cannot wait for the caller to drain standard error."""
    shim = tmp_path / "python3"
    shim.write_text("#!/bin/sh\necho failure >&2\nexit 1\n")
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
    read, write = os.pipe()
    try:
        os.set_blocking(write, False)
        try:
            while True:
                os.write(write, b"x" * 4096)
        except BlockingIOError:
            os.set_blocking(write, True)
        with subprocess.Popen([WRAPPER, "true"], env=env, stderr=write) as child:
            try:
                assert child.wait(timeout=2) == 0
            finally:
                os.close(read)
    finally:
        os.close(write)


def test_delayed_helper_exit_excluded_from_elapsed(tmp_path: Path) -> None:
    """An observer ready before helper exit waits until the compiler launch."""
    shim = tmp_path / "python3"
    actual = shutil.which("python3")
    assert actual
    shim.write_text(f'#!/bin/sh\n"{actual}" "$@"\nsleep 1.2\n')
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_SECS": ".1"}
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "echo launched >&2; sleep .4"],
        env=env,
        capture_output=True,
        check=True,
        timeout=6,
    )
    assert result.stderr.startswith(b"launched\n")
    assert b"elapsed=0s" in result.stderr
    assert b"elapsed=1s" not in result.stderr
