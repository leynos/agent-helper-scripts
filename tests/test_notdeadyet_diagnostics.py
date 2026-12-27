"""Check that optional cache diagnostics cannot block compiler startup."""

import os
import shutil
import signal
import subprocess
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
    marker = " </proc/uptime; then"
    assert source.count(marker) == 1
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
                assert child.wait(timeout=5) == 0
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
                pytest.fail("startup diagnostic blocked on a full stderr pipe")

        os.set_blocking(read, False)
        assert os.read(read, filled_bytes + 1) == b"x" * filled_bytes
        if missing_timeout:
            assert not helper_started.exists()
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
    assert result.returncode == 7
    assert result.stdout == b"prefix:source"
    invocations = cache_log.read_text().splitlines() if cache_log.exists() else []
    assert invocations == ([str(compiler)] if sccache_is_available else [])
    for message in expected_messages:
        assert message.encode() in result.stderr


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
                assert child.wait(timeout=5) == 0
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
                pytest.fail("missing basename blocked compiler startup on stderr")
    finally:
        os.close(write_fd)
        os.close(read_fd)
