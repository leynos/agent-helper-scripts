"""Unit tests for the sweep's pure parsers and partial-clone policy."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIRECTORY))

from adr_serial_sweep_model import RefTip, SweepError
from adr_serial_sweep_parse import (
    lazy_fetch_guard_error,
    parse_for_each_ref,
    parse_git_version,
    parse_log_records,
    parse_ls_tree_paths,
    parse_promisor_config,
    strip_record_terminator,
)


def test_for_each_ref_skips_symbolic_refs_and_counts_remotes() -> None:
    """Symbolic refs are excluded and remote names are deduplicated."""
    listing = parse_for_each_ref(
        "refs/remotes/origin/HEAD\tdeadbeef\trefs/remotes/origin/main\n"
        "refs/heads/topic\t1111111111111111111111111111111111111111\t\n"
        "refs/remotes/origin/main\t2222222222222222222222222222222222222222\t\n"
        "refs/remotes/origin/topic\t4444444444444444444444444444444444444444\t\n"
        "refs/remotes/upstream/main\t3333333333333333333333333333333333333333\t\n"
    )

    assert listing.tips == (
        RefTip(
            ref="refs/heads/topic",
            commit="1111111111111111111111111111111111111111",
        ),
        RefTip(
            ref="refs/remotes/origin/main",
            commit="2222222222222222222222222222222222222222",
        ),
        RefTip(
            ref="refs/remotes/origin/topic",
            commit="4444444444444444444444444444444444444444",
        ),
        RefTip(
            ref="refs/remotes/upstream/main",
            commit="3333333333333333333333333333333333333333",
        ),
    )
    assert listing.local_count == 1
    assert listing.remote_count == 3
    assert listing.remote_names == ("origin", "upstream")


def test_for_each_ref_rejects_a_malformed_record() -> None:
    """A record without three fields is an incomplete inventory."""
    with pytest.raises(SweepError, match="unexpected git for-each-ref"):
        parse_for_each_ref("refs/heads/topic\tdeadbeef\n")


def test_ls_tree_paths_split_only_on_nul() -> None:
    """A line separator inside a path stays part of that path."""
    assert parse_ls_tree_paths(
        "docs/adrs/adr-0001-one.md\0docs/adrs/adr-0002-two\u2028draft\0"
    ) == (
        "docs/adrs/adr-0001-one.md",
        "docs/adrs/adr-0002-two\u2028draft",
    )


def test_log_records_parse_dates_and_reject_bad_rows() -> None:
    """Log records carry parsed author and committer dates."""
    record = parse_log_records(
        "1111111111111111111111111111111111111111"
        "\t2026-11-20T00:00:00+00:00"
        "\t2026-11-21T00:00:00+00:00\n",
        "docs/adrs/adr-0001-one.md",
    )

    assert record[0].commit == "1" * 40
    assert record[0].author_datetime.isoformat() == "2026-11-20T00:00:00+00:00"
    assert (
        record[0].committer_datetime.isoformat()
        == "2026-11-21T00:00:00+00:00"
    )
    with pytest.raises(SweepError, match="unexpected git log output"):
        parse_log_records("not-a-record\n", "docs/adrs/adr-0001-one.md")


def test_version_parsing_accepts_git_suffixes() -> None:
    """Git's platform suffixes do not prevent version comparison."""
    assert parse_git_version("git version 2.45.0.windows.1\n") == (2, 45, 0)
    assert parse_git_version("not a git version") is None


def test_lazy_fetch_guard_requires_git_2_45() -> None:
    """A partial clone is refused only when lazy fetching cannot be disabled."""
    assert lazy_fetch_guard_error("git version 2.44.0\n") is not None
    assert lazy_fetch_guard_error("git version 2.45.0\n") is None
    assert "unexpected git version" in (
        lazy_fetch_guard_error("not a version") or ""
    )


def test_promisor_config_requires_a_true_value() -> None:
    """A false promisor entry does not make the clone partial."""
    assert parse_promisor_config("remote.origin.promisor true\n") is True
    assert parse_promisor_config("remote.origin.promisor false\n") is False
    assert parse_promisor_config("") is False


def test_strip_record_terminator_removes_exactly_one_newline() -> None:
    """A path ending in a newline keeps that newline."""
    assert strip_record_terminator("/tmp/repo\n") == "/tmp/repo"
    assert strip_record_terminator("/tmp/repo\n\n") == "/tmp/repo\n"
    assert strip_record_terminator("/tmp/repo") == "/tmp/repo"