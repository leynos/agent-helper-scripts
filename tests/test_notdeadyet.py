"""Exercise the standalone compiler heartbeat through real child processes."""

import os
import signal
import subprocess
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


def test_active_contract(environment: dict[str, str]) -> None:
    """Share the active-only example with Buildlimits ADR 0023."""
    result = subprocess.run(
        [
            WRAPPER,
            "bash",
            "-c",
            "sleep 1; echo output; echo err >&2; exit 7",
            "compiler",
            "--crate-name",
            "shared_probe",
        ],
        capture_output=True,
        env=environment,
        timeout=15,
        text=True,
    )
    assert result.returncode == 7
    assert result.stdout == "output\n"
    assert "err\n" in result.stderr
    assert "[build-limits]" not in result.stderr
    assert "[rustc-heartbeat] crate=shared_probe still compiling at " in result.stderr
    assert "elapsed=" in result.stderr


@pytest.mark.parametrize("interval", ["nan", "inf", "0", "-1", "invalid"])
def test_bad_interval(
    environment: dict[str, str], interval: str, tmp_path: Path
) -> None:
    """Invalid diagnostics must preserve compiler input and clean the spool."""
    environment["RUSTC_HEARTBEAT_SECS"] = interval
    result = subprocess.run(
        [WRAPPER, "cat", "-"],
        input=b"source",
        capture_output=True,
        env=environment,
        timeout=10,
        check=True,
    )
    assert result.stdout == b"source"
    assert not result.stderr
    assert not list(tmp_path.iterdir())


def test_external_owner(environment: dict[str, str], tmp_path: Path) -> None:
    """An existing owner receives the untouched invocation and sole ticker."""
    cache = tmp_path / "sccache"
    cache.write_text("#!/bin/sh\nexit 9\n")
    cache.chmod(0o700)
    environment["SCCACHE_DIR"] = str(tmp_path)
    assert subprocess.call([WRAPPER, "true"], env=environment) == 9
    environment["RUSTC_HEARTBEAT_OWNER"] = "external"
    result = subprocess.run(
        [WRAPPER, "bash", "-c", 'sleep 0.4; echo "$1"; cat', "compiler", "-"],
        input=b"source",
        capture_output=True,
        env=environment,
        timeout=10,
        check=True,
    )
    assert result.stdout == b"-\nsource"
    assert not result.stderr


def test_cancellation(environment: dict[str, str], tmp_path: Path) -> None:
    """A direct termination request reaches the compiler and reaps the ticker."""
    with subprocess.Popen(
        [WRAPPER, "bash", "-c", "echo $$; exec sleep 15", "compiler", "-"],
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stdout
        pid = int(child.stdout.readline())
        child.terminate()
        child.communicate(timeout=6)
        assert child.returncode == 128 + signal.SIGTERM
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert not list(tmp_path.iterdir())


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
    assert output.stat().st_size > 0


def test_closed_observer(environment: dict[str, str]) -> None:
    """Losing the progress reader must leave compiler output intact."""
    with subprocess.Popen(
        [WRAPPER, "bash", "-c", "sleep 0.6; echo complete"],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        assert child.stderr
        child.stderr.close()
        assert child.wait(timeout=10) == 0
        assert child.stdout and child.stdout.read() == b"complete\n"
