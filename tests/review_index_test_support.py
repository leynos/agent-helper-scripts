"""Load the shipped review-index helper for tests by path.

The helper ships inside the skill directory rather than as an importable
package, so tests load it from its file location. Loading the shipped file,
rather than a test copy, means the tests exercise the code an agent is told to
run.
"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "skills" / "pr-babysitting" / "scripts" / "review_index.py"


def load_helper() -> ModuleType:
    """Import the shipped helper without treating the skill as a package.

    The module is registered in `sys.modules` before execution because
    `dataclasses` resolves a class's defining module there. Python 3.13 raises
    for an unregistered module when it processes a dataclass, so registration
    is required rather than cosmetic.
    """
    spec = spec_from_file_location("review_index_helper", HELPER)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


review_index = load_helper()