"""Exercise the Bash wrapper by launching real compiler-like child processes.

These tests keep the ``notdeadyet`` process, stream, signal, and cache-composition
boundaries observable instead of calling the embedded observer functions.
"""

import os
import re
import select
import shutil
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    """Isolate cache composition and timing from the developer's shell."""
    return {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "RUSTC_HEARTBEAT_SECS": "0.1",
    }


def _active_compiler(
    environment: dict[str, str], minimum_elapsed: int
) -> subprocess.CompletedProcess[str]:
    """Release the compiler only after observing the required active heartbeat."""
    command = [
        WRAPPER,
        "bash",
        "-c",
        "IFS= read -r _; echo output; echo err >&2; exit 7",
        "compiler",
        "--crate-name",
        "shared_probe",
    ]
    deadline = time.monotonic() + 5
    with subprocess.Popen(
        command,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        assert child.stdin is not None, (
            "the active compiler input barrier was not available"
        )
        assert child.stderr is not None, (
            "the active observer must provide a diagnostic stream"
        )
        stderr = bytearray()
        try:
            while not any(
                int(value) >= minimum_elapsed
                for value in re.findall(rb"elapsed=(\d+)s", bytes(stderr))
            ):
                remaining = deadline - time.monotonic()
                assert remaining > 0, (
                    "the active compiler did not report the required heartbeat before the deadline"
                )
                ready, _, _ = select.select([child.stderr], [], [], remaining)
                assert ready, (
                    "the active compiler did not report the required heartbeat before the deadline"
                )
                chunk = os.read(child.stderr.fileno(), 4096)
                assert chunk, (
                    "the observer closed before reporting the required heartbeat"
                )
                stderr.extend(chunk)
            stdout, trailing_stderr = child.communicate(input=b"continue\n", timeout=5)
            stderr.extend(trailing_stderr)
            return subprocess.CompletedProcess(
                command, child.returncode, stdout.decode(), stderr.decode()
            )
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)


def test_active_contract(environment: dict[str, str]) -> None:
    """Share the active-only example with Buildlimits ADR 0023."""
    environment["TZ"] = "UTC-11"
    started = time.time()
    result = _active_compiler(environment, minimum_elapsed=0)
    assert result.returncode == 7, "the compiler's exit status must pass through"
    assert result.stdout == "output\n", "compiler stdout must pass through unchanged"
    assert "err\n" in result.stderr, "compiler stderr must pass through unchanged"
    assert "[build-limits]" not in result.stderr, (
        "standalone mode must not claim Buildlimits ownership"
    )
    assert (
        "[rustc-heartbeat] crate=shared_probe still compiling at " in result.stderr
    ), "the active compiler must emit a crate-labelled heartbeat"
    stamps = re.findall(r"at (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)", result.stderr)
    assert stamps, "heartbeat timestamps must use the UTC format"
    for stamp in stamps:
        instant = datetime.fromisoformat(stamp).timestamp()
        assert int(started) <= instant <= time.time(), (
            "heartbeat timestamps must remain inside the test's wall-clock window"
        )
    assert "elapsed=" in result.stderr, "active heartbeats must include elapsed time"


@pytest.mark.parametrize("interval", ["nan", "inf", "0", "-1", "invalid"])
def test_bad_interval(environment: dict[str, str], interval: str) -> None:
    """Invalid intervals preserve input and produce no early heartbeat."""
    environment["RUSTC_HEARTBEAT_SECS"] = interval
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "sleep .3; cat"],
        input=b"source",
        capture_output=True,
        check=False,
        env=environment,
        timeout=10,
    )
    assert result.stdout == b"source", "the compiler must receive its original stdin"
    assert not result.stderr, "invalid intervals must not emit an early heartbeat"


def test_external_owner(environment: dict[str, str], tmp_path: Path) -> None:
    """An existing owner receives the untouched invocation and sole ticker."""
    cache = tmp_path / "sccache"
    cache.write_text("#!/bin/sh\nexit 9\n")
    cache.chmod(0o700)
    environment["SCCACHE_DIR"] = str(tmp_path)
    assert subprocess.call([WRAPPER, "true"], env=environment) == 9, (
        "the existing sccache wrapper's exit status must be preserved"
    )
    environment["RUSTC_HEARTBEAT_OWNER"] = "external"
    result = subprocess.run(
        [WRAPPER, "bash", "-c", 'sleep 0.4; echo "$1"; cat; exit 23', "compiler", "-"],
        input=b"source",
        capture_output=True,
        check=False,
        env=environment,
        timeout=10,
    )
    assert result.returncode == 23, (
        "the externally wrapped compiler's status must pass through"
    )
    assert result.stdout == b"-\nsource", (
        "the compiler argument and stdin must pass through"
    )
    assert not result.stderr, "external ownership must suppress wrapper diagnostics"


def test_cancellation(environment: dict[str, str]) -> None:
    """Termination preserves compiler status and closes inherited pipes."""
    with subprocess.Popen(
        [WRAPPER, "bash", "-c", "echo $$; exec sleep 15", "compiler", "-"],
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stdout, (
            "the compiler must report its pid for the cancellation check"
        )
        pid = int(child.stdout.readline())
        child.terminate()
        child.communicate(timeout=6)
        assert child.returncode == -signal.SIGTERM, (
            "termination status must reach the wrapper caller"
        )
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_real_compiler(environment: dict[str, str], tmp_path: Path) -> None:
    """Compile a translation unit without bypassing Rust admission."""
    output = tmp_path / "example.o"
    subprocess.run(
        [WRAPPER, "cc", "-x", "c", "-c", "-", "-o", output],
        input=b"int example(void) { return 7; }\n",
        env=environment,
        timeout=30,
        check=True,
    )
    assert output.stat().st_size > 0, "the wrapped compiler must produce object output"


def test_closed_observer(environment: dict[str, str]) -> None:
    """Losing the progress reader must leave compiler output intact."""
    with subprocess.Popen(
        [WRAPPER, "bash", "-c", "sleep 0.6; echo complete"],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stderr, (
            "the observer pipe must be available to close during the test"
        )
        child.stderr.close()
        assert child.wait(timeout=10) == 0, (
            "a closed observer must not block compiler completion"
        )
        assert child.stdout and child.stdout.read() == b"complete\n", (
            "compiler stdout must remain intact after the observer closes"
        )


def test_standalone_preserves_arguments_and_stdin(environment: dict[str, str]) -> None:
    """A dash stays an argument and the compiler receives its original input."""
    result = subprocess.run(
        [WRAPPER, "bash", "-c", 'printf "%s\\n" "$1"; cat', "compiler", "-"],
        input=b"source",
        capture_output=True,
        check=False,
        env=environment,
        timeout=10,
    )
    assert result.stdout == b"-\nsource", (
        "the dash argument and compiler stdin must be preserved"
    )


def test_interrupt_reaches_a_compiler_handler(environment: dict[str, str]) -> None:
    """A direct interrupt retains the compiler's chosen exit code."""
    code = "import signal,time; signal.signal(signal.SIGINT,lambda *_:exit(23)); print('ready',flush=True); time.sleep(20)"
    with subprocess.Popen(
        [WRAPPER, "python3", "-c", code],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stdout and child.stdout.readline() == b"ready\n", (
            "the signal-handling compiler must announce readiness"
        )
        child.send_signal(signal.SIGINT)
        child.communicate(timeout=5)
        assert child.returncode == 23, (
            "the compiler's caught-interrupt exit code must be retained"
        )


@pytest.mark.parametrize("group", [False, True])
def test_ignored_termination_can_finish_normally(
    environment: dict[str, str], group: bool
) -> None:
    """An ignoring compiler keeps its own completion semantics after cancellation."""
    code = "import signal; signal.signal(signal.SIGTERM,signal.SIG_IGN); print('ready',flush=True); input(); exit(17)"
    with subprocess.Popen(
        [WRAPPER, "python3", "-c", code],
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        assert child.stdout and child.stdout.readline() == b"ready\n", (
            "the termination-ignoring compiler must announce readiness"
        )
        if group:
            os.killpg(child.pid, signal.SIGTERM)
        else:
            child.terminate()
        child.communicate(input=b"continue\n", timeout=5)
        assert child.returncode == 17, (
            "the compiler must finish with its own status after termination"
        )


def test_stalled_observer_cannot_hold_verbose_start(
    environment: dict[str, str],
) -> None:
    """A full diagnostic pipe leaves compiler startup and completion available."""
    read, write = os.pipe()
    os.set_blocking(write, False)
    try:
        while True:
            os.write(write, b"x" * 4096)
    except BlockingIOError:
        pass
    os.set_blocking(write, True)
    environment["RUSTC_HEARTBEAT_VERBOSE"] = "1"
    try:
        with subprocess.Popen(
            [WRAPPER, "true"], env=environment, stderr=write
        ) as child:
            assert child.wait(timeout=5) == 0, (
                "a full observer pipe must not block compiler startup"
            )
    finally:
        os.close(write)
        os.close(read)


def test_active_elapsed_is_monotonic(environment: dict[str, str]) -> None:
    """Buffered delivery preserves elapsed time until one active second is seen."""
    environment["RUSTC_HEARTBEAT_SECS"] = "0.1"
    result = _active_compiler(environment, minimum_elapsed=1)
    assert result.returncode == 7, "the compiler must finish after reporting progress"
    elapsed = [int(value) for value in re.findall(r"elapsed=(\d+)s", result.stderr)]
    assert elapsed, "the active compiler must emit at least one heartbeat"
    assert elapsed == sorted(elapsed), (
        "reported active elapsed time must not move backwards"
    )
    assert elapsed[-1] >= 1, (
        "the long-running compiler must report at least one elapsed second"
    )


@pytest.mark.parametrize("interval", ["nan", "inf", "-1", "0", "invalid", "999999"])
def test_invalid_or_upper_bound_interval_has_no_early_pulse(
    environment: dict[str, str], interval: str
) -> None:
    """Fallback and upper-bound settings cannot become a busy ticker."""
    environment["RUSTC_HEARTBEAT_SECS"] = interval
    result = subprocess.run(
        [WRAPPER, "sleep", ".3"],
        env=environment,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, (
        "the wrapper must preserve the short compiler's status"
    )
    assert result.stderr == b"", "fallback and maximum intervals must not pulse early"


def test_cargo_check_smoke(tmp_path: Path) -> None:
    """A wrapped offline Cargo check completes successfully."""
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname="heartbeat_smoke"\nversion="0.0.0"\nedition="2021"\n'
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src/lib.rs").write_text("pub fn answer() -> u8 { 42 }\n")
    env = os.environ.copy()
    for key in ("SCCACHE_DIR", "SCCACHE_BUCKET", "SCCACHE_WEBDAV_ENDPOINT"):
        env.pop(key, None)
    env["RUSTC_HEARTBEAT_SECS"] = ".1"
    env["CARGO_TARGET_DIR"] = str(WRAPPER.parent / "target" / "heartbeat-smoke")
    with subprocess.Popen(
        [WRAPPER, "cargo", "check", "--offline"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        _wait_for_compilation(child)


def _wait_for_compilation(child: subprocess.Popen[bytes]) -> bytes:
    """Wait for a Rust smoke test while admission continues to make progress."""
    last_progress = time.monotonic()
    while True:
        try:
            _, stderr = child.communicate(timeout=30)
            break
        except subprocess.TimeoutExpired as pending:
            # Admission heartbeats establish a healthy queued request. Only
            # unexplained execution time consumes the smoke-test budget.
            output = pending.stderr or b""
            recent = output[-32768:]
            lock_position = output.rfind(b"Blocking waiting for file lock")
            compiling_position = max(
                output.rfind(b"Checking "), output.rfind(b"Compiling ")
            )
            if (
                b"waiting for a compile slot" in recent
                or lock_position > compiling_position
            ):
                last_progress = time.monotonic()
            if time.monotonic() - last_progress > 300:
                child.terminate()
                child.communicate(timeout=30)
                pytest.fail("Rust smoke exceeded 300 seconds without queue progress")
    assert child.returncode == 0, (
        f"the Cargo smoke compiler must succeed: {stderr.decode()}"
    )
    return stderr


@pytest.mark.parametrize("termination", [signal.SIGKILL, signal.SIGTERM, signal.SIGINT])
def test_compiler_signal_exit_is_preserved(
    environment: dict[str, str], termination: int
) -> None:
    """The wrapper mirrors signal exits including uncatchable termination."""
    result = subprocess.run(
        [
            WRAPPER,
            "python3",
            "-c",
            (
                "import os,signal,sys; n=int(sys.argv[1]); "
                "signal.signal(n,signal.SIG_DFL) if n!=signal.SIGKILL else None; "
                "os.kill(os.getpid(),n)"
            ),
            str(termination),
        ],
        env=environment,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == -termination, (
        "the wrapper must preserve the compiler signal exit"
    )
    assert b"Traceback" not in result.stderr, (
        "signal termination must not become a Python traceback"
    )


def test_direct_rust_metadata_smoke(tmp_path: Path) -> None:
    """A direct Rust compilation produces metadata without jobserver warnings."""
    compiler = shutil.which("rustc")
    assert compiler, "rustc must be installed for the metadata smoke test"
    read, write = os.pipe()
    try:
        env = os.environ.copy()
        for name in ("SCCACHE_DIR", "SCCACHE_BUCKET", "SCCACHE_WEBDAV_ENDPOINT"):
            env.pop(name, None)
        env["CARGO_MAKEFLAGS"] = f"-j --jobserver-auth={read},{write}"
        command = [WRAPPER]
        if wrapper := env.get("RUSTC_WRAPPER"):
            command.append(wrapper)
        source = tmp_path / "example.rs"
        source.write_text("fn main() {}")
        target = WRAPPER.parent / "target" / "heartbeat-smoke"
        target.mkdir(parents=True, exist_ok=True)
        output = target / f"example-{os.getpid()}.rmeta"
        output.unlink(missing_ok=True)
        command.extend([compiler, str(source), "--emit=metadata", "-o", str(output)])
        with subprocess.Popen(
            command,
            env=env,
            pass_fds=(read, write),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as child:
            stderr = _wait_for_compilation(child)
        assert output.is_file(), "direct wrapped rustc must create metadata output"
        output.unlink()
        assert b"jobserver" not in stderr.lower(), (
            "direct rustc must not inherit invalid jobserver flags"
        )
    finally:
        os.close(read)
        os.close(write)
