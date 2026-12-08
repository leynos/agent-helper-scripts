"""Reconciliation, recovery and confirmation tests for the review-index helper."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from review_index_test_support import (
    BASE,
    CONFIRMATION,
    HEAD,
    OTHER_BASE,
    REQUEST,
    ROW,
    SOURCE,
    _comment,
    _found,
    _index,
    _row,
    _run_helper,
    _write,
    review_index,
)


def test_differing_confirmation_notes_are_preserved() -> None:
    """Two different retained notes are both kept and reported."""
    index = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=review_index.UNAVAILABLE,
            confirmation_notes=("handoff note",),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert any("confirmed:" in note for note in finding.confirmation_notes)
    assert "handoff note" in finding.confirmation_notes
    assert any(
        "differing confirmation notes" in conflict
        for conflict in ledger.conflicts
    )


def test_merge_fills_a_request_on_a_known_disposition() -> None:
    """A GitHub finding supplies a missing request link without changing state."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (
        review_index.Finding(SOURCE, disposition="fixed", request=REQUEST),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].disposition == "fixed"
    assert ledger.findings[0].request == REQUEST


def test_rebuild_preserves_unknown_findings_and_pending_drafts() -> None:
    """Recovery keeps unresolved findings, pending drafts and revision evidence."""
    index = _index(
        7,
        rows=(
            _row(disposition="", source=f"{SOURCE}-unknown"),
            _row(disposition="fixed", source=f"{SOURCE}-fixed"),
        ),
    )
    drafts = (
        review_index.Draft("unposted acknowledgement"),
        review_index.Draft("published reply", published_url=CONFIRMATION),
    )
    evidence = (
        review_index.LocalEvidence(revision=BASE, summary="gates passed"),
        review_index.LocalEvidence(revision=HEAD, summary="spelling failed"),
    )
    ledger = review_index.rebuild_ledger(_found(index), drafts, evidence)
    assert [finding.disposition for finding in ledger.findings] == [
        review_index.UNKNOWN,
        "fixed",
    ]
    assert [draft.body for draft in ledger.pending_drafts] == [
        "unposted acknowledgement"
    ]
    assert [draft.body for draft in ledger.posted_drafts] == [
        "published reply"
    ]
    assert ledger.posted_drafts[0].published_url == CONFIRMATION
    assert [item.revision for item in ledger.evidence] == [BASE, HEAD]


def test_rebuild_without_an_index_keeps_pending_drafts() -> None:
    """A lost or unpublished index does not discard local coordination."""
    ledger = review_index.rebuild_ledger(
        review_index.find_index((), 326),
        (review_index.Draft("unposted"),),
        (review_index.LocalEvidence(BASE, "gates"),),
    )
    assert ledger.findings == ()
    assert [draft.body for draft in ledger.pending_drafts] == ["unposted"]
    assert [item.revision for item in ledger.evidence] == [BASE]


def test_rebuild_refuses_a_competing_index() -> None:
    """Recovery does not return an empty ledger when the index is ambiguous."""
    lookup = review_index.find_index(((_index(7), _index(8)),), 326)
    with pytest.raises(ValueError, match="competing"):
        review_index.rebuild_ledger(lookup, (), ())


def test_rebuild_reads_an_edited_banner_in_place() -> None:
    """A changed index body replaces the earlier rows rather than merging them."""
    first = _index(7, rows=(_row(disposition="fixed"),))
    edited = _index(7, rows=(_row(disposition="rejected", evidence="evidence"),))
    before = review_index.rebuild_ledger(_found(first), (), ())
    after = review_index.rebuild_ledger(_found(edited), (), ())
    assert before.findings[0].disposition == "fixed"
    assert after.findings[0].disposition == "rejected"
    assert after.findings[0].evidence == "evidence"


def test_rebuild_preserves_a_github_finding_missing_from_the_index() -> None:
    """Recovery keeps an unresolved GitHub finding the index does not name."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (review_index.Finding(f"{SOURCE}-2"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert [finding.source for finding in ledger.findings] == [
        f"{SOURCE}-2",
        SOURCE,
    ]
    assert ledger.findings[0].disposition == review_index.UNKNOWN


def test_rebuild_prefers_the_published_disposition_and_fills_unknown() -> None:
    """The index owns a known disposition; an edited finding fills a gap."""
    index = _index(
        7,
        rows=(
            _row(disposition="fixed"),
            _row(disposition="", evidence="", source=f"{SOURCE}-2"),
        ),
    )
    github = (
        review_index.Finding(SOURCE, disposition="rejected", evidence="new"),
        review_index.Finding(f"{SOURCE}-2", evidence="edited"),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    by_source = {finding.source: finding for finding in ledger.findings}
    assert by_source[SOURCE].disposition == "fixed"
    assert by_source[f"{SOURCE}-2"].disposition == review_index.UNKNOWN
    assert by_source[f"{SOURCE}-2"].evidence == "edited"


def test_merge_does_not_promote_a_pending_row_to_confirmed() -> None:
    """A GitHub finding cannot attach a candidate to a pending index row."""
    index = _index(7, rows=(_row(disposition="", confirmation="pending"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.confirmed_candidate is None
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate == review_index.Candidate(BASE, HEAD)


def test_merge_preserves_a_later_response_beside_a_known_disposition() -> None:
    """A supplied response and evidence are kept beside the published state."""
    index = _index(7, rows=(_row(evidence="index evidence"),))
    github = (
        review_index.Finding(
            SOURCE,
            evidence="later evidence",
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.disposition == "fixed"
    assert finding.evidence == "index evidence"
    assert finding.github_evidence == ("later evidence",)
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate == review_index.Candidate(BASE, HEAD)
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )


def test_confirmation_state_pending_wins_over_a_stray_candidate() -> None:
    """A contradictory pending state never reports confirmed."""
    for confirmation, expected in (
        (review_index.PENDING, review_index.PENDING),
        (f"pending: {REQUEST}", review_index.PENDING),
        ("", review_index.UNAVAILABLE),
        (f"{CONFIRMATION} (not confirmed)", review_index.UNAVAILABLE),
        ("http-not-a-url", review_index.UNAVAILABLE),
    ):
        finding = review_index.Finding(
            SOURCE,
            confirmation=confirmation,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        )
        assert (
            review_index.confirmation_state(
                finding, review_index.Candidate(BASE, HEAD)
            )
            == expected
        )


def test_confirmation_state_rejects_a_differing_retained_pair() -> None:
    """A list pair differing from the published pair needs reconciliation."""
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
        github_confirmations=(
            review_index.ConfirmationPair(
                f"{CONFIRMATION}-other",
                review_index.Candidate(OTHER_BASE, HEAD),
            ),
        ),
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_unavailable_state_with_retained_evidence_reports_conflicted() -> None:
    """Direct confirmation reports retained evidence beside unavailable."""
    finding = review_index.Finding(
        SOURCE,
        confirmation=review_index.UNAVAILABLE,
        github_confirmations=(
            review_index.ConfirmationPair(
                CONFIRMATION, review_index.Candidate(BASE, HEAD)
            ),
        ),
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_confirmation_state_accepts_an_exact_retained_pair() -> None:
    """A lone retained pair matching the published pair may confirm."""
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
        github_confirmations=(
            review_index.ConfirmationPair(
                CONFIRMATION, review_index.Candidate(BASE, HEAD)
            ),
        ),
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFIRMED
    )


def test_merge_does_not_adopt_a_contradictory_pending_response() -> None:
    """A pending response with a candidate is not adopted as a confirmation."""
    index = _index(7, rows=(_row(disposition="", confirmation="unavailable"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=f"pending: {REQUEST}",
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.confirmation == review_index.UNAVAILABLE
    assert finding.confirmed_candidate is None
    assert finding.github_confirmation == ""


def test_merge_tracks_an_edited_source_banner() -> None:
    """Repeated recovery picks up the banner's edited evidence and response."""
    index = _index(7, rows=(_row(evidence="index evidence"),))
    first = review_index.Finding(
        SOURCE,
        evidence="first banner",
        confirmation=f"{CONFIRMATION}-first",
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    edited = review_index.Finding(
        SOURCE,
        evidence="edited banner",
        confirmation=f"{CONFIRMATION}-edited",
        confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
    )
    before = review_index.rebuild_ledger(_found(index), (), (), (first,))
    after = review_index.rebuild_ledger(_found(index), (), (), (edited,))
    assert before.findings[0].github_evidence == ("first banner",)
    assert after.findings[0].github_evidence == ("edited banner",)
    assert after.findings[0].github_confirmation == f"{CONFIRMATION}-edited"
    assert after.findings[0].github_confirmed_candidate == (
        review_index.Candidate(OTHER_BASE, HEAD)
    )
    assert after.findings[0].disposition == "fixed"


def test_unindexed_finding_reports_conflicted() -> None:
    """A supplied finding with no index row never reports confirmed."""
    index = _index(7)
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.conflicted is True
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_retained_auxiliary_conflict_is_persisted() -> None:
    """A bound auxiliary pair differing from the published pair is flagged."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=review_index.PENDING,
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.conflicted is True
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_merge_rejects_duplicate_supplied_identities() -> None:
    """A repeated supplied identity fails before a lossy merge."""
    index = _index(7, rows=(_row(),))
    github = (
        review_index.Finding(SOURCE, evidence="one"),
        review_index.Finding(SOURCE, evidence="two"),
    )
    with pytest.raises(ValueError, match="duplicate supplied finding identity"):
        review_index.rebuild_ledger(_found(index), (), (), github)


def test_confirmation_state_reports_a_conflict() -> None:
    """A differing auxiliary pair reports conflicted, never confirmed."""
    published = review_index.Candidate(BASE, HEAD)
    for supplied, supplied_candidate in (
        (CONFIRMATION, review_index.Candidate(OTHER_BASE, HEAD)),
        (CONFIRMATION, None),
    ):
        finding = review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=published,
            github_confirmation=supplied,
            github_confirmed_candidate=supplied_candidate,
        )
        assert (
            review_index.confirmation_state(finding, published)
            == review_index.CONFLICTED
        )
    plain = review_index.Finding(
        SOURCE, confirmation=CONFIRMATION, confirmed_candidate=published
    )
    assert (
        review_index.confirmation_state(plain, published)
        == review_index.CONFIRMED
    )


def test_confirmation_state_reports_conflict_before_state() -> None:
    """A persisted conflict is reported before pending or unavailable."""
    for confirmation in (review_index.PENDING, review_index.UNAVAILABLE):
        finding = review_index.Finding(
            SOURCE, confirmation=confirmation, conflicted=True
        )
        assert (
            review_index.confirmation_state(
                finding, review_index.Candidate(BASE, HEAD)
            )
            == review_index.CONFLICTED
        )


def test_confirmation_state_honours_a_persisted_conflict() -> None:
    """A conflict flag keeps the state conflicted even when pairs now match."""
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
        github_confirmation=CONFIRMATION,
        github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        conflicted=True,
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_merge_keeps_an_unbound_response_unpaired() -> None:
    """An unbound primary response does not acquire an auxiliary candidate."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=f"{CONFIRMATION}-primary",
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.github_confirmation == f"{CONFIRMATION}-primary"
    assert finding.github_confirmed_candidate is None
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing supplied confirmations" in conflict
    )
    assert CONFIRMATION in conflict
    assert BASE in conflict


def test_merge_reports_a_differing_supplied_disposition() -> None:
    """A supplied disposition that differs from the index is reported."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (review_index.Finding(SOURCE, disposition="rejected"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].disposition == "fixed"
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied disposition" in conflict
    )
    assert "rejected" in conflict
    assert "fixed" in conflict


def test_merge_reports_and_retains_an_unknown_row_supplied_disposition() -> None:
    """A supplied disposition on an unknown row is reported and retained."""
    index = _index(7, rows=(_row(disposition="", evidence="", confirmation=""),))
    github = (review_index.Finding(SOURCE, disposition="fixed"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.disposition == review_index.UNKNOWN
    assert finding.github_dispositions == ("fixed",)
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied disposition" in conflict
    )
    assert "fixed" in conflict
    assert "unknown" in conflict


def test_handoff_keeps_a_retained_supplied_disposition() -> None:
    """Replaying a handoff keeps the auxiliary disposition stable."""
    index = _index(7, rows=(_row(disposition="", evidence="", confirmation=""),))
    supplied = (review_index.Finding(SOURCE, disposition="fixed"),)
    first = review_index.rebuild_ledger(_found(index), (), (), supplied)
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    assert second.findings[0].disposition == review_index.UNKNOWN
    assert second.findings[0].github_dispositions == ("fixed",)


def test_handoff_preserves_conflicting_dispositions_across_an_index_change() -> None:
    """Changing the index does not overwrite an earlier supplied disposition."""
    fixed = _index(7, rows=(_row(disposition="fixed"),))
    unknown = _index(
        7, rows=(_row(disposition="", evidence="", confirmation=""),)
    )
    supplied = (review_index.Finding(SOURCE, disposition="rejected"),)
    first = review_index.rebuild_ledger(_found(fixed), (), (), supplied)
    assert first.findings[0].disposition == "fixed"
    assert first.findings[0].github_dispositions == ("rejected",)
    same = review_index.rebuild_ledger(_found(fixed), (), (), first.findings)
    assert same.findings[0].github_dispositions == ("rejected",)
    assert any(
        "supplied disposition" in conflict for conflict in same.conflicts
    )
    second = review_index.rebuild_ledger(
        _found(unknown), (), (), first.findings
    )
    assert second.findings[0].disposition == review_index.UNKNOWN
    assert second.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in second.conflicts
    )
    third = review_index.rebuild_ledger(
        _found(unknown), (), (), second.findings
    )
    assert third.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in third.conflicts
    )


def test_handoff_preserves_competing_request_links() -> None:
    """A findings-list handoff keeps the competing supplied request link."""
    row = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    supplied = (review_index.Finding(SOURCE, request=f"{REQUEST}-2"),)
    first = review_index.rebuild_ledger(_found(row), (), (), supplied)
    assert first.findings[0].request == REQUEST
    assert first.findings[0].github_requests == (f"{REQUEST}-2",)
    second = review_index.rebuild_ledger(_found(row), (), (), first.findings)
    assert second.findings[0].github_requests == (f"{REQUEST}-2",)
    assert any(
        "competing request links" in conflict
        for conflict in second.conflicts
    )
    changed = _index(
        7, rows=(_row(confirmation=f"pending: {REQUEST}-3"),)
    )
    third = review_index.rebuild_ledger(
        _found(changed), (), (), second.findings
    )
    assert third.findings[0].request == f"{REQUEST}-3"
    assert third.findings[0].github_requests == (f"{REQUEST}-2", REQUEST)


def test_handoff_reports_a_dropped_request_link() -> None:
    """Removing the published request does not hide the retained links."""
    row = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    supplied = (review_index.Finding(SOURCE, request=f"{REQUEST}-2"),)
    first = review_index.rebuild_ledger(_found(row), (), (), supplied)
    removed = _index(7, rows=(_row(confirmation="pending"),))
    second = review_index.rebuild_ledger(
        _found(removed), (), (), first.findings
    )
    assert second.findings[0].request == REQUEST
    assert second.findings[0].github_requests == (f"{REQUEST}-2",)
    assert any(
        "has no published counterpart" in conflict
        for conflict in second.conflicts
    )
    third = review_index.rebuild_ledger(
        _found(removed), (), (), second.findings
    )
    assert any(
        "has no published counterpart" in conflict
        for conflict in third.conflicts
    )


def test_rebuild_reports_an_unbound_response_differing_from_the_row() -> None:
    """A different unbound supplied response is reported on the first rebuild."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    finding = review_index.Finding(
        SOURCE, confirmation=f"{CONFIRMATION}-unbound"
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), (finding,))
    result = ledger.findings[0]
    assert result.conflicted is True
    assert any("differs from published" in conflict for conflict in ledger.conflicts)


def test_rebuild_reports_a_same_url_response_that_became_unbound() -> None:
    """Editing a bound response to the same URL without a candidate conflicts."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    finding = review_index.Finding(SOURCE, confirmation=CONFIRMATION)
    ledger = review_index.rebuild_ledger(_found(index), (), (), (finding,))
    result = ledger.findings[0]
    assert result.conflicted is True
    assert any("differs from published" in conflict for conflict in ledger.conflicts)


def test_rebuild_ignores_an_auxiliary_state_beside_a_bound_response() -> None:
    """An auxiliary pending state is not a competing response pair."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
        github_confirmation=review_index.PENDING,
    )
    first = review_index.rebuild_ledger(_found(index), (), (), (finding,))
    assert not any(
        "competing supplied confirmations" in conflict
        for conflict in first.conflicts
    )
    assert first.findings[0].conflicted is False
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    assert not any(
        "competing supplied confirmations" in conflict
        for conflict in second.conflicts
    )


def test_handoff_reports_competing_list_pairs_against_a_pending_row() -> None:
    """Competing list pairs stay reported across a findings-list replay."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    primary = review_index.Candidate(BASE, HEAD)
    other = review_index.Candidate(OTHER_BASE, HEAD)
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=primary,
        github_confirmations=(
            review_index.ConfirmationPair(f"{CONFIRMATION}-old", other),
        ),
    )
    first = review_index.rebuild_ledger(_found(index), (), (), (finding,))
    assert any(
        "competing supplied confirmations" in conflict
        for conflict in first.conflicts
    )
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    assert any(
        "competing supplied confirmations" in conflict
        for conflict in second.conflicts
    )


def test_rebuild_reports_a_list_pair_beside_a_supplied_response() -> None:
    """A retained list pair conflicts even when a supplied response exists."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    finding = review_index.Finding(
        SOURCE,
        confirmation=f"{CONFIRMATION}-supplied",
        github_confirmations=(
            review_index.ConfirmationPair(
                f"{CONFIRMATION}-old",
                review_index.Candidate(OTHER_BASE, HEAD),
            ),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), (finding,))
    result = ledger.findings[0]
    assert result.conflicted is True
    assert any("retained auxiliary" in conflict for conflict in ledger.conflicts)


def test_handoff_preserves_competing_confirmation_pairs() -> None:
    """A findings-list handoff keeps both competing supplied pairs."""
    row = _index(7, rows=(_row(confirmation="pending"),))
    primary = review_index.Candidate(BASE, HEAD)
    auxiliary = review_index.Candidate(OTHER_BASE, HEAD)
    supplied = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=primary,
            github_confirmation=f"{CONFIRMATION}-aux",
            github_confirmed_candidate=auxiliary,
        ),
    )
    first = review_index.rebuild_ledger(_found(row), (), (), supplied)
    pairs = {
        pair.url: pair.candidate
        for pair in first.findings[0].github_confirmations
    }
    assert pairs[CONFIRMATION] == primary
    assert pairs[f"{CONFIRMATION}-aux"] == auxiliary
    second = review_index.rebuild_ledger(
        _found(row), (), (), first.findings
    )
    assert {
        pair.url: pair.candidate
        for pair in second.findings[0].github_confirmations
    } == pairs


def test_merge_reports_an_edited_response_candidate() -> None:
    """An edited response candidate is reported against the published pair."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].confirmed_candidate == (
        review_index.Candidate(BASE, HEAD)
    )
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied confirmation" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict


def test_merge_retains_an_unbound_response() -> None:
    """A response URL without a candidate is retained but stays unconfirmed."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    github = (review_index.Finding(SOURCE, confirmation=CONFIRMATION),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate is None
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )


def test_merge_reports_competing_request_links() -> None:
    """Distinct index and supplied requests are both reported."""
    index = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    github = (review_index.Finding(SOURCE, request=f"{REQUEST}-2"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].request == REQUEST
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing request links" in conflict
    )
    assert REQUEST in conflict
    assert f"{REQUEST}-2" in conflict


def test_merge_reports_the_same_response_with_different_candidates() -> None:
    """A changed candidate for one response URL is a conflict, not a silent edit."""
    index = _index(7, rows=(_row(),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing supplied confirmations" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict


def test_cli_rejects_duplicate_supplied_identities(tmp_path: Path) -> None:
    """The CLI refuses a duplicate handoff record with a bounded diagnostic."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    handoff_path = _write(
        tmp_path,
        "handoff.json",
        {
            "findings": [
                {"source": SOURCE, "evidence": "one"},
                {"source": SOURCE, "evidence": "two"},
            ]
        },
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert done.returncode == 2
    assert "duplicate supplied finding identity" in done.stderr


def test_repeated_recovery_keeps_evidence_entries_stable() -> None:
    """Replaying a handoff deduplicates complete evidence observations."""
    index = _index(7, rows=(_row(evidence=""),))
    supplied = (
        review_index.Finding(
            SOURCE,
            evidence="one; two",
            github_evidence=("banner",),
        ),
    )
    first = review_index.rebuild_ledger(_found(index), (), (), supplied)
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    third = review_index.rebuild_ledger(
        _found(index), (), (), second.findings
    )
    assert second.findings[0].github_evidence == ("one; two", "banner")
    assert third.findings[0].github_evidence == ("one; two", "banner")
