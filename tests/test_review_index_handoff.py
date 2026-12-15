"""In-memory handoff replay and restoration tests.

The module covers disposition, request and confirmation preservation across
replayed findings lists, including persisted conflicts and restored rows. It
exercises :mod:`review_index_recovery`, :mod:`review_index_merge` and
:mod:`review_index_confirmation` through the shared replay helper.
"""

from __future__ import annotations

from collections.abc import Iterable

from review_index_test_support import (
    _replay,
    BASE,
    HEAD,
    OTHER_BASE,
    SOURCE,
    CONFIRMATION,
    REQUEST,
    REQUEST_ALT,
    REQUEST_THIRD,
    _index,
    _row,
)

from review_index_types import (
    Conflict,
    CONFIRMED,
    CONFLICTED,
    UNKNOWN,
    Candidate,
    ConfirmationPair,
    Finding,
)
from review_index_messages import format_conflict
from review_index_confirmation import (
    confirmation_state,
)

def _messages(conflicts: Iterable[Conflict]) -> tuple[str, ...]:
    """Render structured conflicts for message assertions."""
    return tuple(format_conflict(conflict) for conflict in conflicts)


def test_handoff_keeps_a_retained_supplied_disposition() -> None:
    """Replaying a handoff keeps the auxiliary disposition stable."""
    index = _index(7, rows=(_row(disposition="", evidence="", confirmation=""),))
    supplied = (Finding(SOURCE, disposition="fixed"),)
    first = _replay(index, supplied)
    second = _replay(index, first.findings)
    assert second.findings[0].disposition == UNKNOWN
    assert second.findings[0].github_dispositions == ("fixed",)


def test_handoff_preserves_conflicting_dispositions_across_an_index_change() -> None:
    """Changing the index does not overwrite an earlier supplied disposition."""
    fixed = _index(7, rows=(_row(disposition="fixed"),))
    unknown = _index(
        7, rows=(_row(disposition="", evidence="", confirmation=""),)
    )
    supplied = (Finding(SOURCE, disposition="rejected"),)
    first = _replay(fixed, supplied)
    assert first.findings[0].disposition == "fixed"
    assert first.findings[0].github_dispositions == ("rejected",)
    same = _replay(fixed, first.findings)
    assert same.findings[0].github_dispositions == ("rejected",)
    assert any(
        "supplied disposition" in conflict for conflict in _messages(same.conflicts)
    )
    second = _replay(unknown, first.findings)
    assert second.findings[0].disposition == UNKNOWN
    assert second.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in _messages(second.conflicts)
    )
    third = _replay(unknown, second.findings)
    assert third.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in _messages(third.conflicts)
    )


def test_handoff_preserves_competing_request_links() -> None:
    """A findings-list handoff keeps the competing supplied request link."""
    row = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    supplied = (Finding(SOURCE, request=REQUEST_ALT),)
    first = _replay(row, supplied)
    assert first.findings[0].request == REQUEST
    assert first.findings[0].github_requests == (REQUEST_ALT,)
    second = _replay(row, first.findings)
    assert second.findings[0].github_requests == (REQUEST_ALT,)
    assert any(
        "competing request links" in conflict
        for conflict in _messages(second.conflicts)
    )
    changed = _index(
        7, rows=(_row(confirmation=f"pending: {REQUEST_THIRD}"),)
    )
    third = _replay(changed, second.findings)
    assert third.findings[0].request == REQUEST_THIRD
    assert third.findings[0].github_requests == (REQUEST_ALT, REQUEST)


def test_handoff_reports_a_dropped_request_link() -> None:
    """Removing the published request does not hide the retained links."""
    row = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    supplied = (Finding(SOURCE, request=REQUEST_ALT),)
    first = _replay(row, supplied)
    removed = _index(7, rows=(_row(confirmation="pending"),))
    second = _replay(removed, first.findings)
    assert second.findings[0].request == REQUEST
    assert second.findings[0].github_requests == (REQUEST_ALT,)
    assert any(
        "has no published counterpart" in conflict
        for conflict in _messages(second.conflicts)
    )
    third = _replay(removed, second.findings)
    assert any(
        "has no published counterpart" in conflict
        for conflict in _messages(third.conflicts)
    )


def test_handoff_reports_competing_list_pairs_against_a_pending_row() -> None:
    """Competing list pairs stay reported across a findings-list replay."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    primary = Candidate(BASE, HEAD)
    other = Candidate(OTHER_BASE, HEAD)
    finding = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=primary,
        github_confirmations=(
            ConfirmationPair(f"{CONFIRMATION}-old", other),
        ),
    )
    first = _replay(index, (finding,))
    assert any(
        "competing supplied confirmations" in conflict
        for conflict in _messages(first.conflicts)
    )
    second = _replay(index, first.findings)
    assert any(
        "competing supplied confirmations" in conflict
        for conflict in _messages(second.conflicts)
    )


def test_handoff_preserves_competing_confirmation_pairs() -> None:
    """A findings-list handoff keeps both competing supplied pairs."""
    row = _index(7, rows=(_row(confirmation="pending"),))
    primary = Candidate(BASE, HEAD)
    auxiliary = Candidate(OTHER_BASE, HEAD)
    supplied = (
        Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=primary,
            github_confirmation=f"{CONFIRMATION}-aux",
            github_confirmed_candidate=auxiliary,
        ),
    )
    first = _replay(row, supplied)
    pairs = {
        pair.url: pair.candidate
        for pair in first.findings[0].github_confirmations
    }
    assert pairs[CONFIRMATION] == primary
    assert pairs[f"{CONFIRMATION}-aux"] == auxiliary
    second = _replay(row, first.findings)
    assert {
        pair.url: pair.candidate
        for pair in second.findings[0].github_confirmations
    } == pairs


def test_restored_row_clears_the_missing_row_conflict() -> None:
    """Restoring a matching row clears the missing-row blocker."""
    empty = _index(7)
    supplied = (
        Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=Candidate(BASE, HEAD),
        ),
    )
    first = _replay(empty, supplied)
    assert first.findings[0].missing_index_row is True
    assert first.findings[0].conflicted is False
    assert (
        confirmation_state(
            first.findings[0], Candidate(BASE, HEAD)
        )
        == CONFLICTED
    )
    restored = _index(
        7,
        rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
    )
    second = _replay(restored, first.findings)
    assert second.findings[0].missing_index_row is False
    assert second.findings[0].conflicted is False
    assert (
        confirmation_state(
            second.findings[0], Candidate(BASE, HEAD)
        )
        == CONFIRMED
    )


def test_persisted_confirmation_conflict_survives_a_missing_row() -> None:
    """A genuine conflict remains after a missing row is restored."""
    unavailable = _index(7, rows=(_row(confirmation="unavailable"),))
    supplied = (
        Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=Candidate(BASE, HEAD),
        ),
    )
    first = _replay(unavailable, supplied)
    assert first.findings[0].conflicted is True
    empty = _index(7)
    second = _replay(empty, first.findings)
    assert second.findings[0].missing_index_row is True
    assert second.findings[0].conflicted is True
    restored = _index(
        7,
        rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
    )
    third = _replay(restored, second.findings)
    assert third.findings[0].missing_index_row is False
    assert third.findings[0].conflicted is True
    assert (
        confirmation_state(
            third.findings[0], Candidate(BASE, HEAD)
        )
        == CONFLICTED
    )


def test_scalar_only_unbound_response_is_stable_across_replays() -> None:
    """A scalar-only response reports one conflict before and after replay."""
    index = _index(7, rows=(_row(confirmation="unavailable"),))
    finding = Finding(SOURCE, github_confirmation=CONFIRMATION)
    first = _replay(index, (finding,))
    first_messages = _messages(first.conflicts)
    assert len(first_messages) == 1
    assert "supplied auxiliary" in first_messages[0]
    assert first.findings[0].conflicted is True
    second = _replay(index, first.findings)
    assert _messages(second.conflicts) == first_messages
    assert second.findings[0].conflicted is True
