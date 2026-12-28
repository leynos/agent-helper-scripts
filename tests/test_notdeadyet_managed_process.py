"""Exercise notdeadyet at stalled-helper and managed-compiler boundaries."""

import errno
import os
import select
import shutil
import signal
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


@contextmanager
def _stalled_compiler(
    tmp_path: Path,
) -> Iterator[tuple[subprocess.Popen[bytes], int, Path]]:
    """Keep the observer blocked while a compiler child uses an inherited pipe."""
    shim = tmp_path / "python3"
    gate = tmp_path / "observer-gate"
    os.mkfifo(gate)
    helper_pid = tmp_path / "observer.pid"
    shim.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$$" > "$OBSERVER_PID_FILE"\n'
        'IFS= read -r _ < "$OBSERVER_GATE"\n'
    )
    shim.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "OBSERVER_GATE": str(gate),
        "OBSERVER_PID_FILE": str(helper_pid),
    }
    gate_fd = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
    pipe_read, pipe_write = os.pipe()
    child = None
    try:
        child = subprocess.Popen(
            [
                WRAPPER,
                "/bin/bash",
                "-c",
                'printf "compiler-started\\n"; printf "compiler-fd\\n" >&"$1"; exit 7',
                "compiler",
                str(pipe_write),
            ],
            pass_fds=(pipe_write,),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        os.close(pipe_write)
        pipe_write = -1
        yield child, pipe_read, helper_pid
    finally:
        os.write(gate_fd, b"release\n")
        os.close(gate_fd)
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
        if pipe_write >= 0:
            os.close(pipe_write)
        os.close(pipe_read)


def _observer_pid(pid_file: Path, timeout: float) -> int:
    """Wait for the deliberately stalled interpreter to publish its PID."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            contents = pid_file.read_text()
            if not contents.endswith("\n"):
                raise ValueError("PID write is incomplete")
            pid = int(contents)
        except (FileNotFoundError, ValueError):
            pass
        else:
            if pid > 0:
                return pid
        time.sleep(0.01)
    raise AssertionError("the observer shim did not publish a complete PID before timeout")


def _pipe_data_until_eof(descriptor: int, timeout: float) -> bytes:
    """Require EOF even after all expected bytes have arrived."""
    output = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready, _, _ = select.select([descriptor], [], [], deadline - time.monotonic())
        if not ready:
            break
        data = os.read(descriptor, 4096)
        if not data:
            return bytes(output)
        output.extend(data)
    raise AssertionError("compiler pipe remained open after exit")


def test_stalled_python_releases_inherited_descriptors(tmp_path: Path) -> None:
    """A stalled observer cannot delay launch or retain the compiler's pipe."""
    with _stalled_compiler(tmp_path) as (child, pipe_read, pid_file):
        observer_pid = _observer_pid(pid_file, timeout=5)
        assert child.stdout is not None
        ready, _, _ = select.select([child.stdout], [], [], 5)
        assert ready, "the compiler did not start while the observer was stalled"
        assert child.stdout.readline() == b"compiler-started\n"
        os.kill(observer_pid, 0)
        assert child.wait(timeout=5) == 7
        assert _pipe_data_until_eof(pipe_read, timeout=1) == b"compiler-fd\n"
        assert child.stderr is not None
        assert _pipe_data_until_eof(child.stderr.fileno(), timeout=1) == b""
        os.kill(observer_pid, 0)


def _rustc_has_source_open(source: Path) -> bool:
    """Find a live rustc process whose argv names this test's source file."""
    source_argument = os.fsencode(str(source))
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            executable = Path(os.readlink(process / "exe")).name
            if executable != "rustc":
                continue
            arguments = (process / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if source_argument in arguments:
            return True
    return False


def _try_open_fifo_writer(fifo: Path) -> int | None:
    """Return a writer when some compiler process has opened the FIFO."""
    try:
        return os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ENXIO:
            return None
        raise


def _drain_stderr(stream, diagnostics: bytearray) -> None:
    """Discard current progress while retaining a bounded diagnostic tail."""
    while select.select([stream], [], [], 0)[0]:
        chunk = os.read(stream.fileno(), 4096)
        if not chunk:
            return
        diagnostics.extend(chunk)
        if len(diagnostics) > 65536:
            del diagnostics[:-65536]


def _remember_diagnostics(diagnostics: bytearray, chunk: bytes) -> None:
    """Keep the most recent 64 KiB for a bounded failure explanation."""
    diagnostics.extend(chunk)
    if len(diagnostics) > 65536:
        del diagnostics[:-65536]


def _count_markers(
    pending: bytearray, chunk: bytes, marker: bytes
) -> tuple[bytearray, int]:
    """Count complete standalone pulse lines and retain a partial final line."""
    pending.extend(chunk)
    count = 0
    while b"\n" in pending:
        line, _, remainder = pending.partition(b"\n")
        pending = bytearray(remainder)
        if line.startswith(marker):
            count += 1
    return pending, count


def _read_progress(stream, timeout: float) -> bytes | None:
    """Return one available stream read, or None when no bytes are ready."""
    if not select.select([stream], [], [], timeout)[0]:
        return None
    chunk = os.read(stream.fileno(), 4096)
    if not chunk:
        raise EOFError("managed wrapper closed progress output")
    return chunk


class _CompilerObservation:
    """Sample /proc only after a compiler has opened the payload FIFO."""

    def __init__(self, source: Path, stream, diagnostics: bytearray) -> None:
        """Bind the process identity and diagnostic stream used by the wait."""
        self.source = source
        self.stream = stream
        self.diagnostics = diagnostics
        self.confirmed = False
        self.next_scan = 0.0

    def sample(self, writer: int | None) -> None:
        """Confirm the source-opening process is rustc, at most once per second."""
        if writer is None:
            return
        if self.confirmed:
            return
        now = time.monotonic()
        if now < self.next_scan:
            return
        self.next_scan = now + 1
        if _rustc_has_source_open(self.source):
            _drain_stderr(self.stream, self.diagnostics)
            self.confirmed = True


def _acquire_fifo_writer(
    fifo: Path, writer: int | None, deadline: float
) -> tuple[int | None, float]:
    """Open once rustc waits on the FIFO and start its fixed active deadline."""
    if writer is not None:
        return writer, deadline
    writer = _try_open_fifo_writer(fifo)
    if writer is None:
        return None, deadline
    return writer, time.monotonic() + 180


def _queue_deadline(writer: int | None, deadline: float) -> float:
    """Refresh only while the managed request has no FIFO reader yet."""
    if writer is not None:
        return deadline
    return time.monotonic() + 180


def _fail_if_child_exited(
    child: subprocess.Popen[bytes], diagnostics: bytearray
) -> None:
    """Raise with captured progress if the managed wrapper exits too early."""
    if child.poll() is not None:
        raise AssertionError(diagnostics.decode("utf-8", errors="replace"))


def _fail_if_deadline_passed(deadline: float, diagnostics: bytearray) -> None:
    """Raise with recent output after an output-free compiler wait."""
    if time.monotonic() >= deadline:
        raise AssertionError(diagnostics.decode("utf-8", errors="replace"))


def _wait_for_rustc_heartbeats(
    child: subprocess.Popen[bytes], fifo: Path, source: Path, crate: str
) -> int:
    """Hold a real rustc read while waiting for two fresh wrapper pulses."""
    assert child.stderr is not None
    stream = child.stderr
    marker = f"[rustc-heartbeat] crate={crate} still compiling at ".encode()
    diagnostics = bytearray()
    pending = bytearray()
    writer = None
    observation = _CompilerObservation(source, stream, diagnostics)
    pulses = 0
    deadline = time.monotonic() + 180
    try:
        while pulses < 2:
            writer, deadline = _acquire_fifo_writer(fifo, writer, deadline)
            observation.sample(writer)
            _fail_if_child_exited(child, diagnostics)
            remaining = deadline - time.monotonic()
            _fail_if_deadline_passed(deadline, diagnostics)
            chunk = _read_progress(stream, min(0.1, remaining))
            if chunk is None:
                continue
            _remember_diagnostics(diagnostics, chunk)
            deadline = _queue_deadline(writer, deadline)
            if observation.confirmed:
                pending, found = _count_markers(pending, chunk, marker)
                pulses += found
        assert writer is not None
        return writer
    except BaseException:
        if writer is not None:
            os.close(writer)
        raise


def _send_fifo_payload(fifo: Path, payload: bytes) -> bool:
    """Supply one payload to an open rustc FIFO reader if one is waiting."""
    writer = _try_open_fifo_writer(fifo)
    if writer is None:
        return False
    try:
        os.write(writer, payload)
    finally:
        os.close(writer)
    return True


def _capture_available_output(stream, diagnostics: bytearray) -> None:
    """Read available stderr without waiting for the next progress line."""
    chunk = _read_progress(stream, 0.05)
    if chunk:
        _remember_diagnostics(diagnostics, chunk)


def _feed_fifo_until_exit(
    child: subprocess.Popen[bytes], fifo: Path, payload: bytes
) -> tuple[bytes, int]:
    """Supply FIFO reads, including a possible sccache probe and compile read."""
    assert child.stderr is not None
    diagnostics = bytearray()
    writes = 0
    deadline = time.monotonic() + 180
    while child.poll() is None:
        _fail_if_deadline_passed(deadline, diagnostics)
        try:
            _capture_available_output(child.stderr, diagnostics)
        except EOFError:
            # Both pulses arrived. stderr can close before poll sees exit.
            break
        writes += _send_fifo_payload(fifo, payload)
    _, remainder = child.communicate(timeout=10)
    diagnostics.extend(remainder)
    return bytes(diagnostics), writes


@pytest.mark.slow
def test_real_managed_compiler_emits_heartbeat(tmp_path: Path) -> None:
    """A real admitted rustc stays active through fresh standalone pulses."""
    admission_wrapper = shutil.which("build-limits-rustc")
    rustc = shutil.which("rustc")
    if admission_wrapper is None or rustc is None:
        pytest.skip("managed Rust admission and rustc are required")

    fifo = tmp_path / "rustc-stdin"
    os.mkfifo(fifo)
    source = tmp_path / "input.rs"
    crate = "managed_fifo_heartbeat"
    source.write_text(
        f'pub const TEST_PATH: &str = "{tmp_path}";\n'
        'pub const DATA: &[u8] = include_bytes!("rustc-stdin");\n'
    )
    payload = b"progress-test-payload"
    output = tmp_path / f"lib{crate}.rmeta"
    env = os.environ.copy()
    env.pop("RUSTC_HEARTBEAT_OWNER", None)
    for name in ("SCCACHE_DIR", "SCCACHE_BUCKET", "SCCACHE_WEBDAV_ENDPOINT"):
        env.pop(name, None)
    env["RUSTC_HEARTBEAT_SECS"] = "0.1"
    env["RUSTC_HEARTBEAT_VERBOSE"] = "0"
    env["BUILD_LIMITS_HEARTBEAT_SECS"] = "45"
    child = None
    fifo_writer = -1
    try:
        child = subprocess.Popen(
            [
                str(WRAPPER),
                admission_wrapper,
                rustc,
                str(source),
                "--crate-name",
                crate,
                "--crate-type",
                "lib",
                "--emit=metadata",
                "--out-dir",
                str(tmp_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        fifo_writer = _wait_for_rustc_heartbeats(child, fifo, source, crate)
        os.write(fifo_writer, payload)
        os.close(fifo_writer)
        fifo_writer = -1
        diagnostics, _ = _feed_fifo_until_exit(child, fifo, payload)
        assert child.returncode == 0, diagnostics.decode("utf-8", errors="replace")
        assert output.is_file()
        assert output.stat().st_size > 0
    finally:
        if fifo_writer >= 0:
            os.close(fifo_writer)
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
