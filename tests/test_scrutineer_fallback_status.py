"""Error handling for the fallback commit-status checkpoint.

The fallback publishes a `gh run watch` snippet that refreshes commit statuses
around each bounded watcher call. These tests execute that snippet against the
argument-validating `gh` double with a failed read and a rate-limit response, so
a missing status result cannot be recorded as a completed checkpoint.
"""

from __future__ import annotations

import time
import typing as typ
from pathlib import Path

import pytest
from cmd_mox import CmdMox, EnvironmentManager, skip_if_unsupported
from scrutineer_actions_support import (
    MISSING_PREREQUISITES,
    Assignment,
    GhDouble,
    GhDoubleOptions,
    assert_gh_is_doubled,
    child_environment,
    preamble,
    run_script,
    snippet_containing,
)

skip_if_unsupported()

if MISSING_PREREQUISITES:  # pragma: no cover - environment guard.
    pytest.skip(
        f"{', '.join(MISSING_PREREQUISITES)} are required to run the fallback "
        "status tests",
        allow_module_level=True,
    )


def _run_fallback(
    tmp_path: Path,
    options: dict[str, typ.Any],
    *,
    bundle: Path | None = None,
    budget: int = 300,
) -> tuple[GhDouble, Path]:
    """Run the published fallback watch snippet once."""
    assignment = Assignment()
    bundle = bundle or (tmp_path / "bundle")
    bundle.mkdir(parents=True, exist_ok=True)
    double = GhDouble(
        assignment,
        GhDoubleOptions(**options),
        bundle_dir=bundle,
    )
    manager = EnvironmentManager()
    with CmdMox(environment=manager) as mox:
        mox.stub("gh").runs(double.handler())
        mox.replay()
        environment = child_environment(bundle)
        shim_dir = manager.shim_dir
        assert shim_dir is not None, "cmd-mox must expose its shim directory"
        assert_gh_is_doubled(environment, shim_dir)
        run_script(
            preamble(assignment, deadline_offset=budget)
            + snippet_containing("gh run watch"),
            bundle_dir=bundle,
            environment=environment,
        )
    assert double.violations == [], double.violations
    return double, bundle


def test_failed_status_read_keeps_the_checkpoint_due(tmp_path: Path) -> None:
    """A failed read preserves an error and does not advance the checkpoint."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 1,
            "pr_checks_stderr": "HTTP 500: server error\n",
        },
    )

    assert double.calls("run", "watch"), "the watcher still runs after a 500"
    assert (bundle / "status-check.due").is_file()
    assert not (bundle / "status-check.last").exists()
    errors = list(bundle.glob("status-check-*.error"))
    assert errors, "the failed read must be preserved"
    assert "HTTP 500" in errors[0].read_text()


def test_rate_limit_backs_off_before_the_watcher(tmp_path: Path) -> None:
    """A rate-limited refresh defers the watcher and retries after backoff."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 1,
            "pr_checks_stderr": (
                "HTTP 403: API rate limit exceeded. Retry-After: 1\n"
            ),
        },
    )

    assert double.calls("run", "watch") == [], (
        "an active backoff must defer the next API call"
    )
    assert (bundle / "status-check.backoff").is_file()
    watch_dir = Path(
        (bundle / "watch-latest").read_text(encoding="utf-8").strip()
    )
    assert (watch_dir / "backoff").is_file()
    assert (watch_dir / "watch.bound").read_text().split()[0] == "124"

    time.sleep(1.1)
    retry, _ = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "Makefile gates\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        bundle=bundle,
    )

    assert retry.calls("run", "watch"), "the watcher resumes after backoff"
    assert (bundle / "status-check.last").is_file()
    assert not (bundle / "status-check.due").exists()