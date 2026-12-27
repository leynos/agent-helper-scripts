"""Snapshot progress messages emitted by the observer and wrapper.

This test captures active pulses, sccache statistics, and both diagnostic
fallbacks from their real emission paths, then redacts variable pulse values.
"""

import importlib.util
import os
import re
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock


def _load_observer() -> ModuleType:
    """Load the observer source embedded in the single-file wrapper."""
    wrapper = Path(__file__).resolve().parents[1] / "notdeadyet"
    program = subprocess.run(
        ["bash", "-c", 'source "$1"; printf "%s" "$observer"', "module", str(wrapper)],
        check=True,
        capture_output=True,
        env={},
    ).stdout
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "observer.py"
        path.write_bytes(program)
        spec = importlib.util.spec_from_file_location("observer_snapshot", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


OBSERVER = _load_observer()
WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def _redact_pulse(line: str) -> str:
    """Normalize UTC and elapsed fields while retaining the output shape."""
    match = re.fullmatch(
        r"\[rustc-heartbeat\] crate=(?P<crate>[^ ]+) "
        r"(?P<state>still compiling) at (?P<timestamp>\d{4}-\d{2}-\d{2}T"
        r"\d{2}:\d{2}:\d{2}Z) elapsed=(?P<elapsed>\d+)s",
        line,
    )
    assert match is not None
    assert match.groupdict() == {
        "crate": "shared_probe",
        "state": "still compiling",
        "timestamp": "2001-02-03T04:05:06Z",
        "elapsed": "17",
    }
    line = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", "<utc>", line)
    return re.sub(r"elapsed=\d+s", "elapsed=<elapsed>s", line)


def test_progress_message_variants_snapshot(snapshot: object, tmp_path: Path) -> None:
    """Pin emitted progress and diagnostic variants with semantic checks."""
    active: list[str] = []
    stopping = Mock()
    stopping.wait.side_effect = [False, True]
    OBSERVER.report(
        stopping,
        {"interval": 1, "started": 21, "verbose": False, "crate": "shared_probe"},
        lambda: "2001-02-03T04:05:06Z",
        lambda: 38.9,
        active.append,
    )
    assert len(active) == 1
    assert "crate=shared_probe still compiling" in active[0]
    redacted_active = _redact_pulse(active[0])

    stats: list[str] = []
    OBSERVER.show_stats(
        "sccache",
        True,
        lambda *_args, **_kwargs: SimpleNamespace(stdout=b"Commands: 1\n"),
        stats.append,
        lambda data: stats.append(data.decode().rstrip()),
    )
    assert stats == ["[rustc-heartbeat] sccache stats:", "Commands: 1"]

    unavailable: list[str] = []

    def fail_statistics(*_args: object, **_kwargs: object) -> None:
        """Make the statistics command unavailable at its normal boundary."""
        raise OSError("sccache is unavailable")

    OBSERVER.show_stats(
        "sccache", True, fail_statistics, unavailable.append, lambda _: None
    )
    assert unavailable == ["[rustc-heartbeat] cache statistics unavailable"]

    python = tmp_path / "python3"
    python.write_text("#!/bin/sh\nexit 1\n")
    python.chmod(0o700)
    result = subprocess.run(
        [WRAPPER, "bash", "-c", "sleep .1"],
        capture_output=True,
        check=True,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "TMPDIR": str(tmp_path),
            "RUSTC_HEARTBEAT_SECS": ".1",
            "RUSTC_HEARTBEAT_VERBOSE": "1",
        },
        timeout=5,
        text=True,
    )
    observer_unavailable = result.stderr.strip()
    assert observer_unavailable == (
        "[rustc-heartbeat] observer unavailable, continuing without progress"
    )

    observed = {
        "active": redacted_active,
        "sccache_stats": stats,
        "cache_statistics_unavailable": unavailable[0],
        "observer_unavailable": observer_unavailable,
    }
    assert observed == snapshot
