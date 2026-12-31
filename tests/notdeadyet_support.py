"""Load the installed wrapper's embedded Python observer for boundary tests."""

import importlib.util
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType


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
        assert spec and spec.loader, (
            "the extracted observer has no import specification or loader"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


OBSERVER = _load_observer()
