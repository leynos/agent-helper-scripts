"""Generated inputs for the standalone observer, without spawning compilers."""

import importlib.util
import math
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st


def _load_observer() -> ModuleType:
    """Load the independent module shipped in the single-file wrapper."""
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
        spec = importlib.util.spec_from_file_location("observer", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


OBSERVER = _load_observer()


@given(st.floats())
def test_interval_is_finite_and_bounded(value: float) -> None:
    """Invalid values fall back and finite positive values saturate."""
    result, reason = OBSERVER.interval_seconds(str(value))
    assert bool(reason) == (not 0.1 <= value <= 86400)
    if not math.isfinite(value) or value <= 0:
        assert result == 45
    else:
        assert result == max(0.1, min(value, 86400))


@given(st.text(max_size=300))
def test_label_is_one_printable_line(value: str) -> None:
    """Labels preserve printable characters within the 128-character limit."""
    result = OBSERVER.crate_label(value)
    assert len(result) == min(128, len(value))
    assert result.isprintable()
    assert OBSERVER.crate_label(result) == result


def test_interval_policy_is_silent(monkeypatch) -> None:
    """Even verbose mode leaves diagnostic delivery to the reporter."""
    messages = []
    monkeypatch.setenv("RUSTC_HEARTBEAT_VERBOSE", "1")
    monkeypatch.setattr(OBSERVER, "write", messages.append)
    for value, expected in (("bad", 45), ("0.01", 0.1), ("999999", 86400)):
        interval, reason = OBSERVER.interval_seconds(value)
        assert interval == expected
        assert reason
    assert messages == []


def test_report_uses_injected_utc(monkeypatch) -> None:
    """The reporter combines the supplied UTC instant and monotonic elapsed time."""
    from unittest.mock import Mock

    stopping = Mock()
    stopping.wait.side_effect = [False, True]
    messages = []
    monkeypatch.setattr(OBSERVER, "write", messages.append)
    monkeypatch.setattr(OBSERVER, "clock", lambda: 25.9)
    options = {"interval": 1, "started": 21, "verbose": False, "crate": "example"}
    OBSERVER.report(stopping, options, lambda: "2001-02-03T04:05:06Z")
    assert messages == [
        "[rustc-heartbeat] crate=example still compiling at 2001-02-03T04:05:06Z elapsed=4s"
    ]


def test_observer_resumes_after_image_sample(monkeypatch) -> None:
    """A descheduled observer must not advance the start past compiler launch."""
    from unittest.mock import Mock

    completion = Mock()
    completion.poll.return_value = []
    now = 11.0

    def sample(_parent):
        """The compiler replaces the sampled shell while the observer sleeps."""
        nonlocal now
        sampled = "wrapper" if now == 11.0 else "compiler"
        now = 15.0
        return sampled

    monkeypatch.setattr(OBSERVER, "os", Mock(read=Mock(return_value=b"10.0")))
    monkeypatch.setattr(OBSERVER, "clock", lambda: now)
    monkeypatch.setattr(OBSERVER, "image_identity", sample)
    assert OBSERVER.await_launch(123, "wrapper", completion) == 11.0
