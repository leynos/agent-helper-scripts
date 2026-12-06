"""Shared loading and execution state for the scripting standards' examples.

The published guide marks each executable fence with an identifier. These
helpers load those fences from the shipped Markdown and execute the Python
ones in an isolated module namespace, so the example tests exercise the
document rather than a copied snippet.

The module also owns the execution log and the run-selection helpers.
`ExampleExecutionLog` records the identifiers whose behaviour ran, the markers
and module names collected by ``tests/conftest.py``, and the marked items that
completed. `RunSelection`, `is_full_test_run`, `invoked_test_modules`, and
`missing_runtime_modules` decide whether a pytest invocation covers the whole
suite. `load_example` loads a fence without recording; `execute` and `invoke`
on the log record completion only after successful work.
``tests/conftest.py`` creates the log in ``pytest_configure`` and consumes it
in its hooks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import importlib.util
import tempfile
from pathlib import Path
from typing import Any

import pytest

from tested_example_test_support import load_tested_examples

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPTING_STANDARDS_PATH = (
    REPOSITORY_ROOT / "documentation-library" / "scripting-standards.md"
)
EXAMPLES = {
    example.identifier: example
    for example in load_tested_examples(SCRIPTING_STANDARDS_PATH, include_illustrative=True)
}

#: The test directory that defines a full run, and the module names whose
#: collected markers the scripting contract requires.
TESTS_DIR = Path(__file__).resolve().parent
SCRIPTING_RUNTIME_MODULES = frozenset(
    {
        "test_scripting_standards_examples",
        "test_scripting_standards_cyclopts_examples",
    }
)


@dataclass(frozen=True, slots=True)
class LogSnapshot:
    """A copy of the execution log state for a nested pytest session."""

    executions: tuple[str, ...]
    collected_markers: frozenset[str]
    collected_modules: frozenset[str]
    collected_marked_items: tuple[tuple[str, frozenset[str]], ...]
    completed_items: frozenset[str]


class ExampleExecutionLog:
    """Track collected markers, executions, and completed marked items.

    One instance backs the scripting example contract. The tests and hooks
    receive it through the ``execution_log`` fixture rather than a module-level
    registry, so the execution log, the collected declarations, and the
    completed marked items stay together and can be snapshotted around nested
    pytest sessions. Completion is tracked per collected item, not per
    identifier: a skipped parameter cannot be covered by a sibling that ran.
    """

    def __init__(self) -> None:
        """Create an empty log."""
        self._executions: list[str] = []
        self._collected_markers: set[str] = set()
        self._collected_modules: set[str] = set()
        self._collected_marked_items: dict[str, frozenset[str]] = {}
        self._completed_items: set[str] = set()

    def record(self, identifier: str) -> None:
        """Record that ``identifier``'s example behaviour has run."""
        self._executions.append(identifier)

    def mark(self) -> int:
        """Return the current end of the execution log."""
        return len(self._executions)

    def executed_since(self, mark: int) -> set[str]:
        """Return the identifiers recorded after ``mark``."""
        return set(self._executions[mark:])

    def replace_collection(
        self,
        markers: Iterable[str],
        modules: Iterable[str],
        marked_items: Mapping[str, Iterable[str]],
    ) -> None:
        """Replace the collected marker, module, and marked-item state."""
        self._collected_markers = set(markers)
        self._collected_modules = set(modules)
        self._collected_marked_items = {
            node_id: frozenset(identifiers)
            for node_id, identifiers in marked_items.items()
        }
        self._completed_items = set()

    def complete_item(self, node_id: str) -> None:
        """Record that the collected item at ``node_id`` completed."""
        self._completed_items.add(node_id)

    @property
    def collected_markers(self) -> set[str]:
        """Return the collected example markers."""
        return set(self._collected_markers)

    @property
    def collected_modules(self) -> set[str]:
        """Return the collected test module names."""
        return set(self._collected_modules)

    def missing_marked_items(self) -> set[str]:
        """Return collected marked items without a completion record."""
        return set(self._collected_marked_items) - self._completed_items

    def execute(
        self,
        identifier: str,
        *,
        filename: Path | None = None,
        also_executes: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Execute an example whose fence runs on import and record the run.

        ``also_executes`` names further examples whose source that import also
        executes, so their records stay tied to the same invocation.
        """
        namespace = load_example(identifier, filename=filename)
        for executed in (identifier, *also_executes):
            self.record(executed)
        return namespace

    def invoke(
        self,
        identifier: str,
        function: Callable[..., Any],
        *args: Any,
    ) -> Any:
        """Invoke an example's callable and record the run only on success."""
        result = function(*args)
        self.record(identifier)
        return result

    def snapshot(self) -> LogSnapshot:
        """Return a copy of the state for a nested pytest session."""
        return LogSnapshot(
            executions=tuple(self._executions),
            collected_markers=frozenset(self._collected_markers),
            collected_modules=frozenset(self._collected_modules),
            collected_marked_items=tuple(
                (node_id, identifiers)
                for node_id, identifiers in self._collected_marked_items.items()
            ),
            completed_items=frozenset(self._completed_items),
        )

    def restore(self, snapshot: LogSnapshot) -> None:
        """Restore a state returned by `snapshot`."""
        self._executions = list(snapshot.executions)
        self._collected_markers = set(snapshot.collected_markers)
        self._collected_modules = set(snapshot.collected_modules)
        self._collected_marked_items = dict(snapshot.collected_marked_items)
        self._completed_items = set(snapshot.completed_items)


@dataclass(frozen=True, slots=True)
class RunSelection:
    """The parts of a pytest invocation that decide full versus selective."""

    args: tuple[str, ...]
    invocation_dir: Path
    keyword: str = ""
    markexpr: str = ""
    deselect: tuple[str, ...] = ()
    last_failed: bool = False
    tests_dir: Path = TESTS_DIR

    @classmethod
    def from_config(cls, config: pytest.Config) -> "RunSelection":
        """Build the selection from a pytest configuration."""
        options = config.option
        return cls(
            args=tuple(config.args),
            invocation_dir=config.invocation_params.dir,
            keyword=options.keyword or "",
            markexpr=options.markexpr or "",
            deselect=tuple(options.deselect or ()),
            last_failed=bool(getattr(options, "lf", False)),
        )


def invoked_test_modules(selection: RunSelection) -> set[Path]:
    """Return the test module paths named by the invocation arguments."""
    modules: set[Path] = set()
    for argument in selection.args:
        path = Path(argument.split("::", 1)[0])
        resolved = (selection.invocation_dir / path).resolve()
        if resolved.is_dir():
            modules.update(
                candidate.resolve() for candidate in resolved.rglob("test_*.py")
            )
        else:
            modules.add(resolved)
    return modules


def _has_selector(selection: RunSelection) -> bool:
    """Return whether a selector, node ID, or last-failed mode narrows the run."""
    if selection.keyword:
        return True
    if selection.markexpr:
        return True
    if selection.deselect:
        return True
    if selection.last_failed:
        return True
    return any("::" in argument for argument in selection.args)


def _covers_every_module(selection: RunSelection) -> bool:
    """Return whether the arguments name every on-disk test module."""
    on_disk = {
        candidate.resolve() for candidate in selection.tests_dir.glob("test_*.py")
    }
    if not on_disk:
        return False
    return on_disk <= invoked_test_modules(selection)


def is_full_test_run(selection: RunSelection) -> bool:
    """Return whether the invocation selects every on-disk test module.

    Node IDs, keyword and marker expressions, and deselections are selective
    even when they happen to mention every module, so the contract comparison
    skips rather than judging an incomplete marker set.
    """
    if _has_selector(selection):
        return False
    if not selection.args:
        return True
    return _covers_every_module(selection)


def missing_runtime_modules(collected_modules: Iterable[str]) -> set[str]:
    """Return the scripting runtime modules absent from a collection."""
    return SCRIPTING_RUNTIME_MODULES - set(collected_modules)


def example_source(identifier: str) -> str:
    """Return the shipped source for one marked scripting-standard example."""
    return EXAMPLES[identifier].body


def execute_source(
    source: str,
    *,
    filename: Path,
    namespace: dict[str, Any],
    module_filename: str = "example.py",
) -> None:
    """Load extracted source as a file-backed module into ``namespace``.

    The source is a fence from a repository-owned guide, read at test time,
    not untrusted input. Writing it to a temporary module and loading that
    module through ``importlib`` avoids direct ``exec`` while preserving the
    caller's ``__file__``, ``__name__`` and other globals. ``module_filename``
    names the temporary module so tracebacks retain the example identifier.
    """
    with tempfile.TemporaryDirectory() as directory:
        module_path = Path(directory) / module_filename
        module_path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(
            str(namespace.get("__name__", "tested_example")),
            module_path,
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load example source from {filename}")
        module = importlib.util.module_from_spec(spec)
        module.__dict__.update(namespace)
        spec.loader.exec_module(module)
        namespace.update(module.__dict__)


def load_example(
    identifier: str,
    *,
    filename: Path | None = None,
) -> dict[str, Any]:
    """Load one shipped Python example without recording an execution.

    Use this when the fence only defines a callable that the test invokes
    afterwards through `ExampleExecutionLog.invoke`.
    """
    example = EXAMPLES[identifier]
    assert example.reason is None, f"cannot execute illustrative example {identifier!r}"
    assert example.language == "python", (
        f"tested example {identifier!r} must be a Python fence"
    )
    example_filename = filename or SCRIPTING_STANDARDS_PATH
    namespace: dict[str, Any] = {
        "__file__": str(example_filename),
        "__name__": "tested_scripting_standards_example",
    }
    execute_source(
        example.body,
        filename=example_filename,
        namespace=namespace,
        module_filename=f"{identifier}.py",
    )
    return namespace
