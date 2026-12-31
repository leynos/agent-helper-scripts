"""Check that optional cache diagnostics cannot block compiler startup."""

import os
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def _restricted_path(directory: Path, *, include_basename: bool) -> str:
    """Expose the wrapper tools needed by a case and omit other commands."""
    directory.mkdir()
    names = ["bash", "timeout", "python3"]
    if include_basename:
        names.append("basename")
    for name in names:
        executable = shutil.which(name)
        assert executable, f"required executable is missing: {name}"
        (directory / name).symlink_to(executable)
    return str(directory)


def _without_uptime_handoff(directory: Path) -> Path:
    """Use a wrapper copy whose optional uptime handoff is unavailable."""
    source = WRAPPER.read_text()
    marker = ' <"${snapshot_config[uptime]}"; then'
    assert source.count(marker) == 1, (
        "the uptime handoff replacement marker must occur exactly once"
    )
    missing_uptime = directory / "missing-uptime"
    wrapper = directory / "notdeadyet-no-uptime"
    wrapper.write_text(source.replace(marker, f' <"{missing_uptime}"; then'))
    wrapper.chmod(0o700)
    return wrapper


@pytest.mark.parametrize("missing_timeout", [False, True])
def test_failed_reporter_with_stalled_reader(
    tmp_path: Path, missing_timeout: bool
) -> None:
    """Startup diagnostics cannot wait for the caller to drain standard error."""
    shim = tmp_path / "python3"
    helper_started = tmp_path / "python3-started"
    shim.write_text(
        '#!/bin/sh\n: > "$OBSERVER_STARTED_FILE"\necho failure >&2\nexit 1\n'
    )
    shim.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "OBSERVER_STARTED_FILE": str(helper_started),
    }
    if missing_timeout:
        (tmp_path / "bash").symlink_to("/bin/bash")
        env["PATH"] = str(tmp_path)
        env["RUSTC_HEARTBEAT_VERBOSE"] = "1"
    read, write = os.pipe()
    try:
        os.set_blocking(write, False)
        filled_bytes = 0
        try:
            while True:
                filled_bytes += os.write(write, b"x" * 4096)
        except BlockingIOError:
            os.set_blocking(write, True)
        with subprocess.Popen(
            [WRAPPER, "/bin/true"],
            env=env,
            stderr=write,
            start_new_session=True,
        ) as child:
            try:
                assert child.wait(timeout=5) == 0, (
                    "a failed reporter must not block on full stderr"
                )
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
                pytest.fail("startup diagnostic blocked on a full stderr pipe")

        os.set_blocking(read, False)
        assert os.read(read, filled_bytes + 1) == b"x" * filled_bytes, (
            "startup diagnostics must not write into the already-full pipe"
        )
        if missing_timeout:
            assert not helper_started.exists(), (
                "missing timeout must not launch the observer"
            )
    finally:
        os.close(write)
        os.close(read)


@pytest.mark.parametrize("observer_fails", [False, True])
@pytest.mark.parametrize(
    ("sccache_is_available", "expected_messages"),
    [
        (
            False,
            (
                "sccache is unavailable; proceeding without it.",
                "Compiler chain:",
            ),
        ),
        (
            True,
            ("Auto-wrapping compiler with sccache", "Compiler chain:"),
        ),
    ],
)
def test_verbose_cache_composition_message_survives_missing_uptime(
    tmp_path: Path,
    observer_fails: bool,
    sccache_is_available: bool,
    expected_messages: tuple[str, ...],
) -> None:
    """Fast compilers retain cache diagnostics when uptime cannot be read."""
    bin_dir = tmp_path / "bin"
    path = _restricted_path(bin_dir, include_basename=True)
    if observer_fails:
        interpreter = bin_dir / "python3"
        interpreter.unlink()
        interpreter.write_text("#!/bin/sh\nexit 1\n")
        interpreter.chmod(0o700)
    cache_log = tmp_path / "cache-invocations"
    if sccache_is_available:
        sccache = bin_dir / "sccache"
        sccache.write_text('#!/bin/sh\necho "$1" >> "$CACHE_LOG"\nexec "$@"\n')
        sccache.chmod(0o700)
    compiler = tmp_path / "compiler"
    compiler.write_text("#!/bin/sh\nprintf prefix:\n/bin/cat\nexit 7\n")
    compiler.chmod(0o700)
    result = subprocess.run(
        [_without_uptime_handoff(tmp_path), compiler],
        input=b"source",
        capture_output=True,
        check=False,
        env={
            "PATH": path,
            "CACHE_LOG": str(cache_log),
            "SCCACHE_DIR": str(tmp_path),
            "RUSTC_HEARTBEAT_VERBOSE": "1",
        },
        timeout=5,
    )
    assert result.returncode == 7, (
        "cache composition must preserve the compiler exit status"
    )
    assert result.stdout == b"prefix:source", (
        "cache composition must preserve compiler stdout and stdin"
    )
    invocations = cache_log.read_text().splitlines() if cache_log.exists() else []
    assert invocations == ([str(compiler)] if sccache_is_available else []), (
        "the cache must run once only when the sccache executable is available"
    )
    for message in expected_messages:
        assert message.encode() in result.stderr, (
            f"missing cache-composition notice: {message}"
        )


def test_stats_detection_without_basename_cannot_block_full_stderr(
    tmp_path: Path,
) -> None:
    """Missing basename cannot block an optional stats check on stderr."""
    path = _restricted_path(tmp_path / "bin", include_basename=False)
    read_fd, write_fd = os.pipe()
    try:
        os.set_blocking(write_fd, False)
        try:
            while True:
                os.write(write_fd, b"x" * 4096)
        except BlockingIOError:
            os.set_blocking(write_fd, True)
        environment = {
            "PATH": path,
            "RUSTC_HEARTBEAT_SCCACHE_STATS": "1",
        }
        with subprocess.Popen(
            [WRAPPER, "/bin/true"],
            env=environment,
            stderr=write_fd,
            start_new_session=True,
        ) as child:
            try:
                assert child.wait(timeout=5) == 0, (
                    "missing basename must not block startup on full stderr"
                )
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
                pytest.fail("missing basename blocked compiler startup on stderr")
    finally:
        os.close(write_fd)
        os.close(read_fd)


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    """Run the test cache before any cache installed on the host."""
    return {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "RUSTC_HEARTBEAT_SECS": "0.1",
        "SCCACHE_DIR": str(tmp_path),
    }


def test_stats_wait_cannot_emit_active_pulses(
    environment: dict[str, str], tmp_path: Path
) -> None:
    """Diagnostics after compiler completion cannot extend the active phase."""
    diagnostics = tmp_path / "diagnostics"
    complete = tmp_path / "statistics-complete"
    os.mkfifo(diagnostics)
    cache = tmp_path / "sccache"
    cache.write_text(
        '#!/bin/sh\nif [ "$1" = --show-stats ]; then\n'
        'exec 9>"$DIAGNOSTIC_FIFO"\n'
        'printf "statistics-start\\n" >&9\n'
        "sleep .15\n"
        'printf "statistics-end\\n" >&9\n'
        ': > "$STATISTICS_COMPLETE"\necho statistics\n'
        'else exec "$@"; fi\n'
    )
    cache.chmod(0o700)
    environment["RUSTC_HEARTBEAT_SCCACHE_STATS"] = "1"
    environment["DIAGNOSTIC_FIFO"] = str(diagnostics)
    environment["STATISTICS_COMPLETE"] = str(complete)
    descriptor = os.open(diagnostics, os.O_RDWR | os.O_NONBLOCK)
    output = bytearray()

    def read_through(marker: bytes) -> None:
        """Consume every byte in the shared stream under a bounded deadline."""
        deadline = time.monotonic() + 5
        while marker not in output:
            remaining = max(0, deadline - time.monotonic())
            assert select.select([descriptor], [], [], remaining)[0], bytes(output)
            output.extend(os.read(descriptor, 4096))

    try:
        with subprocess.Popen(
            [WRAPPER, "bash", "-c", "read -r release"],
            env=environment,
            stdin=subprocess.PIPE,
            stderr=descriptor,
        ) as child:
            assert child.stdin, "the waiting compiler must accept the test release line"
            try:
                read_through(b"still compiling")
                child.stdin.write(b"done\n")
                child.stdin.flush()
                # Deliberately leave statistics output buffered before waiting for
                # the compiler. This covers the old unexamined pending-output gap.
                deadline = time.monotonic() + 5
                while not complete.exists():
                    assert time.monotonic() < deadline, "statistics did not complete"
                    time.sleep(0.005)
                assert child.wait(timeout=5) == 0, (
                    "statistics collection must not block compiler completion"
                )
                read_through(b"statistics\n")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
    finally:
        os.close(descriptor)
    captured = bytes(output)
    before, during = captured.split(b"statistics-start\n", 1)
    during, _after = during.split(b"statistics-end\n", 1)
    assert b"still compiling" in before, (
        "active pulses must stop only after compiler completion"
    )
    assert b"still compiling" not in during, (
        "cache statistics must not extend the active pulse phase"
    )


def test_already_named_cache_is_not_wrapped_again(
    environment: dict[str, str], tmp_path: Path
) -> None:
    """Explicit cache composition retains one cache invocation and compiler IO."""
    calls = tmp_path / "calls"
    cache = tmp_path / "sccache"
    cache.write_text('#!/bin/sh\nprintf "called\\n" >> "$CACHE_CALLS"\nexec "$@"\n')
    cache.chmod(0o700)
    environment["CACHE_CALLS"] = str(calls)
    result = subprocess.run(
        [WRAPPER, str(cache), "bash", "-c", "cat; exit 23"],
        input=b"source",
        check=False,
        capture_output=True,
        env=environment,
        timeout=5,
    )
    assert calls.read_text().splitlines() == ["called"], (
        "the explicitly named cache must run once"
    )
    assert result.returncode == 23, (
        "the named cache must preserve the compiler exit status"
    )
    assert result.stdout == b"source", (
        "the named cache must preserve compiler stdin and stdout"
    )
    assert not result.stderr, (
        "the successful external cache chain must not emit diagnostics"
    )


@pytest.mark.parametrize("verbose", ["0", "1"])
@pytest.mark.parametrize("failure", ["snapshot", "eof"])
def test_observer_loss_diagnostics(tmp_path: Path, failure: str, verbose: str) -> None:
    """Only verbose users hear about missing identity or a lost observer."""
    tools = tmp_path / "tools"
    path = _restricted_path(tools, include_basename=False)
    wrapper = tmp_path / "wrapper"
    source = WRAPPER.read_text()
    if failure == "snapshot":
        source = source.replace("[proc]=/proc", f"[proc]={tmp_path}/absent")
    else:
        (tools / "python3").unlink()
        shim = tools / "python3"
        shim.write_text("#!/bin/sh\necho ready >&3\n")
        shim.chmod(0o700)
    wrapper.write_text(source)
    wrapper.chmod(0o700)
    # The compiler closes its copy of stderr, then waits for stdin. Only the
    # relay can keep stderr open, so hangup proves it finished while we waited.
    with subprocess.Popen(
        [wrapper, "/bin/sh", "-c", "exec 2>&-; read -r release"],
        env={
            "PATH": path,
            "SCCACHE_DIR": str(tmp_path),
            "RUSTC_HEARTBEAT_VERBOSE": verbose,
        },
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as child:
        assert child.stderr is not None, "capture the diagnostic relay"
        watcher = select.poll()
        watcher.register(child.stderr, select.POLLHUP)
        try:
            assert watcher.poll(5000), "the relay must finish before compiler exit"
            assert child.poll() is None, "the compiler must still be waiting"
        finally:
            _, diagnostics = child.communicate(input="release\n", timeout=5)
        assert child.returncode == 0, "observer loss must preserve compiler success"
    if verbose == "0":
        assert not diagnostics, "observer loss must be quiet by default"
    else:
        assert diagnostics.count("observer unavailable") == 1, (
            "report the lost observer once"
        )
        if failure == "snapshot":
            assert "sccache is unavailable" in diagnostics, (
                "retain the cache decision when the identity sample fails"
            )


def test_missing_launch_sample_disables_pulses(tmp_path: Path) -> None:
    """Hold the compiler on stdin until the verbose notice arrives."""
    with subprocess.Popen(
        [_without_uptime_handoff(tmp_path), "/bin/cat"],
        env={
            "PATH": _restricted_path(tmp_path / "bin", include_basename=False),
            "RUSTC_HEARTBEAT_VERBOSE": "1",
            "RUSTC_HEARTBEAT_SECS": "0.1",
        },
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stderr is not None, "capture launch diagnostics"
        try:
            assert select.select([child.stderr], [], [], 5)[0], "no launch notice"
            first = os.read(child.stderr.fileno(), 4096)
            assert b"launch sampling unavailable" in first, first
            assert child.poll() is None, "the compiler must still be waiting"
        finally:
            _, remainder = child.communicate(input=b"", timeout=5)
        assert child.returncode == 0, "missing samples must preserve compiler success"
    diagnostics = first + remainder
    assert b"elapsed=" not in diagnostics, "no pulse can use an absent timestamp"
    assert diagnostics.count(b"launch sampling unavailable") == 1, diagnostics
