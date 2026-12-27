"""Generated inputs for the standalone observer, without spawning compilers."""

import math
import runpy
import tempfile
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st


def _load_observer() -> ModuleType:
    """Load the independent module shipped in the single-file wrapper."""
    source = (Path(__file__).resolve().parents[1] / "notdeadyet").read_text()
    program = source.split("observer='\n", 1)[1].split("\n'\n", 1)[0]
    module = ModuleType("observer")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "observer.py"
        path.write_text(program)
        vars(module).update(runpy.run_path(str(path)))
    return module


OBSERVER = _load_observer()


@given(st.floats())
def test_interval_is_finite_and_bounded(value: float) -> None:
    """Invalid values fall back and finite positive values saturate."""
    result = OBSERVER.interval_seconds(str(value))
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
