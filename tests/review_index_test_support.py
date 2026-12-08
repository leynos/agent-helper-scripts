"""Load the shipped review-index helper for tests by path.

The helper ships inside the skill directory rather than as an importable
package, so tests load it from its file location. Loading the shipped file,
rather than a test copy, means the tests exercise the code an agent is told to
run.
"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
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
    script_dir = str(HELPER.parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    spec.loader.exec_module(module)
    return module


review_index = load_helper()

BASE = "a" * 40


HEAD = "b" * 40


OTHER_BASE = "c" * 40


SOURCE = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-1"


CONFIRMATION = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-2"


REQUEST = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-request"


ROW = "| {source} | {disposition} | {evidence} | {confirmation} |"


def _comment(comment_id: int, body: str) -> object:
    """Build one discussion comment."""
    return review_index.Comment(id=comment_id, body=body)


def _index(
    comment_id: int,
    pr_number: int = 326,
    rows: tuple[str, ...] = (),
) -> object:
    """Build a published index comment with the documented metadata block."""
    table = (
        "| Finding | Disposition | Evidence or follow-up | Confirmation |\n"
        "| --- | --- | --- | --- |\n"
    )
    body = (
        f"<!-- pr-review-index -->\n\nPR: #{pr_number}\n"
        "Repository: leynos/agent-helper-scripts\n"
        f"Base: {BASE}\nHead: {HEAD}\n\n{table}"
        + "".join(f"{row}\n" for row in rows)
    )
    return _comment(comment_id, body)


def _row(
    disposition: str = "fixed",
    evidence: str = "commit abc123",
    confirmation: str = "pending",
    source: str = SOURCE,
    label: str = "",
) -> str:
    """Render one index table row."""
    finding = f"{source} {label}".strip()
    return ROW.format(
        source=finding,
        disposition=disposition,
        evidence=evidence,
        confirmation=confirmation,
    )


def _found(index: object) -> object:
    """Return the found lookup for one index comment."""
    lookup = review_index.find_index(((index,),), 326)
    assert lookup.state == review_index.FOUND
    return lookup


def _run_helper(*arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Run the shipped helper as an agent would, with isolated arguments."""
    return subprocess.run(
        [sys.executable, str(HELPER), *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _write(tmp_path: Path, name: str, payload: object) -> Path:
    """Write one JSON fixture and return its path."""
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path
