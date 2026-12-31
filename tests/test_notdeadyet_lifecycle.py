"""Exercise notdeadyet with real compiler-like children.

Subprocess tests cover process identity, signals, descriptors and child lifetime.
"""

import os
import re
import select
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
deadline = time.monotonic() + 3
while count[0] == 0 and time.monotonic() < deadline:
    time.sleep(.01)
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


def test_early_cancellation_releases_observer_pipes(tmp_path: Path) -> None:
    """Cancelling before compiler readiness leaves no monitor retaining pipes."""
    init = tmp_path / "wait-before-compiler-exec"
    barrier = tmp_path / "compiler-exec-barrier"
    release = tmp_path / "compiler-exec-release"
    os.mkfifo(release)
    init.write_text(
        'trap \'if [[ $BASH_COMMAND == "exec "*compiler_cmd* ]]; then\n'
        'printf ready > "$BARRIER"\n'
        'IFS= read -r _ < "$RELEASE"\n'
        "fi' DEBUG\n"
    )
    env = {
        "PATH": os.environ["PATH"],
        "BASH_ENV": str(init),
        "BARRIER": str(barrier),
        "RELEASE": str(release),
    }
    with subprocess.Popen(
        [WRAPPER, sys.executable, "-c", "import time; time.sleep(20)"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        try:
            deadline = time.monotonic() + 5
            barrier_ready = False
            while time.monotonic() < deadline:
                if barrier.exists() and barrier.read_text() == "ready":
                    barrier_ready = True
                    break
                time.sleep(0.01)
            assert barrier_ready, (
                "wrapper did not write the complete pre-exec barrier before the deadline"
            )
            os.killpg(child.pid, signal.SIGTERM)
            child.communicate(timeout=5)
            assert child.returncode == -signal.SIGTERM, (
                "startup cancellation status changed"
            )
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)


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
    assert result.stderr == b""


def test_delayed_helper_exit_keeps_heartbeat_output(tmp_path: Path) -> None:
    """A delayed helper exit does not suppress the compiler heartbeat."""
    shim = tmp_path / "python3"
    actual = shutil.which("python3")
    assert actual
    shim.write_text(f'#!/bin/sh\n"{actual}" "$@"\nsleep 1.2\n')
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_SECS": ".1"}
    _assert_first_heartbeat_follows_launch(env)


def test_unavailable_uptime_read_cannot_block_a_full_stderr_pipe(
    tmp_path: Path,
) -> None:
    """A /proc/uptime open failure remains isolated from compiler startup."""
    source = WRAPPER.read_text()
    marker = ' <"${snapshot_config[uptime]}"; then'
    assert source.count(marker) == 1
    unavailable_uptime = tmp_path / "missing-uptime"
    wrapper = tmp_path / "notdeadyet-missing-uptime"
    wrapper.write_text(source.replace(marker, f' <"{unavailable_uptime}"; then'))
    wrapper.chmod(0o700)

    read, write = os.pipe()
    try:
        os.set_blocking(write, False)
        try:
            while True:
                os.write(write, b"x" * 4096)
        except BlockingIOError:
            os.set_blocking(write, True)
        child = subprocess.Popen(
            [wrapper, "/bin/true"],
            env={"PATH": os.environ["PATH"]},
            stderr=write,
        )
        try:
            assert child.wait(timeout=5) == 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    finally:
        os.close(write)
        os.close(read)


def test_delay_before_exec_cannot_emit_a_pulse(tmp_path: Path) -> None:
    """Delay only the wrapper between its launch handoff and actual exec."""
    init = tmp_path / "delay"
    init.write_text(
        """trap 'if [[ $BASH_COMMAND == "exec "*compiler_cmd* ]]; then sleep 1.2; fi' DEBUG\n"""
    )
    env = {
        "PATH": os.environ["PATH"],
        "BASH_ENV": str(init),
        "RUSTC_HEARTBEAT_SECS": ".1",
    }
    _assert_first_heartbeat_follows_launch(env)


def _delayed_python3(tmp_path: Path, delay_seconds: float) -> Path:
    """Delay the observer after it receives the wrapper's timestamp."""
    actual = shutil.which("python3")
    assert actual
    shim = tmp_path / "python3"
    shim.write_text(
        f"#!{actual}\nimport os,sys,time\n"
        "original=os.read\n"
        "def delayed(fd,size):\n"
        "    data=original(fd,size)\n"
        f"    if fd==0: time.sleep({delay_seconds})\n"
        "    return data\n"
        "os.read=delayed\n"
        "code=sys.argv[2]; sys.argv=sys.argv[2:]; exec(code)\n"
    )
    shim.chmod(0o700)
    return shim


def test_post_handoff_delays_preserve_heartbeat_order(tmp_path: Path) -> None:
    """Unobserved startup delays do not move a pulse before compiler launch."""
    _delayed_python3(tmp_path, 1.4)
    init = tmp_path / "delay-wrapper"
    init.write_text(
        "trap 'if [[ $BASH_COMMAND == \"exec \"*compiler_cmd* ]]; then sleep 1.2; fi' DEBUG\n"
    )
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "BASH_ENV": str(init),
        "RUSTC_HEARTBEAT_SECS": ".1",
    }
    _assert_first_heartbeat_follows_launch(env)


def _first_pulse(env: dict[str, str]) -> bytes:
    """Hold the compiler open until its first complete heartbeat or the deadline."""
    deadline = time.monotonic() + 6
    with subprocess.Popen(
        [WRAPPER, "/bin/sh", "-c", "echo launched >&2; read -r done"],
        env=env,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stderr and child.stdin
        data = b""
        try:
            while b"still compiling" not in data or not data.endswith(b"\n"):
                remaining = max(0, deadline - time.monotonic())
                assert select.select([child.stderr], [], [], remaining)[0], data
                chunk = os.read(child.stderr.fileno(), 4096)
                assert chunk, data
                data += chunk
            child.stdin.write(b"done\n")
            child.stdin.close()
            assert child.wait(timeout=max(0, deadline - time.monotonic())) == 0
            return data
        finally:
            if child.poll() is None:
                child.kill()


def _assert_first_heartbeat_follows_launch(env: dict[str, str]) -> None:
    """Check real-process pulse format and order without bounding its estimate."""
    lines = _first_pulse(env).splitlines()
    assert lines and lines[0] == b"launched", "compiler launch marker was not first"
    pulse_index = next(
        (index for index, line in enumerate(lines) if b"still compiling" in line),
        None,
    )
    assert pulse_index is not None, "compiler did not emit a heartbeat"
    assert pulse_index > 0, "heartbeat preceded the compiler launch marker"
    assert re.fullmatch(
        rb"\[rustc-heartbeat\] crate=[^\n]* still compiling at "
        rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z elapsed=\d+s",
        lines[pulse_index],
    ), "heartbeat timestamp or sampled elapsed field has an invalid format"


def test_late_observer_emits_a_formatted_heartbeat(tmp_path: Path) -> None:
    """A delayed observer still reports a formatted compiler heartbeat."""
    _delayed_python3(tmp_path, 1.2)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_SECS": ".1"}
    _assert_first_heartbeat_follows_launch(env)


def test_verbose_bootstrap_failure(tmp_path: Path) -> None:
    """An unavailable interpreter is visible when diagnostics are requested."""
    shim = tmp_path / "python3"
    shim.write_text("#!/bin/sh\nexit 1\n")
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_VERBOSE": "1"}
    result = subprocess.run(
        [WRAPPER, "true"], env=env, capture_output=True, check=True, timeout=5
    )
    assert b"observer unavailable" in result.stderr


def test_transient_procfs_failure_does_not_cancel_reporting(tmp_path: Path) -> None:
    """One unavailable image sample during exec must not disable later pulses."""
    shim = tmp_path / "python3"
    actual = shutil.which("python3")
    assert actual
    shim.write_text(
        f"#!{actual}\nimport builtins,sys\n"
        "original=builtins.open\n"
        "samples=0\n"
        "def sample(path,*args,**kwargs):\n"
        "    global samples\n"
        "    if str(path).endswith('/stat'):\n"
        "        samples+=1\n"
        "        if samples==2: raise PermissionError()\n"
        "    return original(path,*args,**kwargs)\n"
        "builtins.open=sample\n"
        "code=sys.argv[2]; sys.argv=sys.argv[2:]; exec(code)\n"
    )
    shim.chmod(0o700)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUSTC_HEARTBEAT_SECS": ".1"}
    assert b"still compiling" in _first_pulse(env)


def test_stopped_reporter_releases_stderr_after_readiness(tmp_path: Path) -> None:
    """A stopped detached reporter must not keep the compiler's stderr open."""
    observer_pid = tmp_path / "observer.pid"
    (tmp_path / "sitecustomize.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def record_child():\n"
        "    Path(os.environ['RECORDER']).write_text(str(os.getpid()))\n"
        "os.register_at_fork(after_in_child=record_child)\n"
    )
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(tmp_path),
        "RECORDER": str(observer_pid),
        "RUSTC_HEARTBEAT_SECS": "0.1",
    }
    with subprocess.Popen(
        [WRAPPER, "/bin/bash", "-c", "read -r _; echo finished >&2; exit 7"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    ) as child:
        assert child.stdin and child.stderr
        try:
            assert select.select([child.stderr], [], [], 5)[0]
            assert b"still compiling" in child.stderr.readline()
            pid = int(observer_pid.read_text())
            descriptor = os.pidfd_open(pid)
            try:
                signal.pidfd_send_signal(descriptor, signal.SIGSTOP)
                status = Path(f"/proc/{pid}/status")
                deadline = time.monotonic() + 5
                while "State:\tT" not in status.read_text():
                    assert time.monotonic() < deadline, "reporter never stopped"
                    time.sleep(0.01)
                _, output = child.communicate(b"go\n", timeout=3)
                assert "State:\tT" in status.read_text()
                assert child.returncode == 7
                assert b"finished\n" in output
            finally:
                signal.pidfd_send_signal(descriptor, signal.SIGCONT)
                os.close(descriptor)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
