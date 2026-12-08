"""Command-line and handoff tests for the review-index helper."""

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
    REQUEST_ALT,
    REQUEST_THIRD,
    review_index,
)

from review_index_types import (
    AGREED_MISSING,
    CONFIRMED,
    CONFLICTED,
    COORDINATE,
    FOUND,
    PENDING,
    STALE,
    UNAVAILABLE,
    UNKNOWN,
    UPDATE,
)

from review_index_parser import (
    parse_index_table,
)


def test_unrecognized_confirmation_becomes_unavailable_with_a_note(
    tmp_path: Path,
) -> None:
    """Unrecognized confirmation text is canonicalized and retained as a note."""
    body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    finding = parse_index_table(body)[0]
    assert finding.confirmation == UNAVAILABLE
    assert finding.confirmation_notes[0].startswith("confirmed:")
    pages_path = _write(
        tmp_path, "pages.json", [[{"id": 7, "body": body}]]
    )
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    result = json.loads(rebuilt.stdout)
    assert result["findings"][0]["confirmation"] == UNAVAILABLE
    assert result["findings"][0]["confirmation_notes"][0].startswith("confirmed:")
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=rebuilt.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        UNAVAILABLE
    )


def test_legacy_confirmation_note_is_read(tmp_path: Path) -> None:
    """A note from the earlier handoff format is retained, not dropped."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="pending"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": UNAVAILABLE,
                "confirmation_note": "legacy note",
            }
        ],
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["findings"][0]["confirmation_notes"] == [
        "legacy note"
    ]


def test_differing_notes_are_stable_across_handoffs(tmp_path: Path) -> None:
    """Repeated handoffs keep the note union and do not duplicate conflicts."""
    index_body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    pages_path = _write(
        tmp_path, "pages.json", [[{"id": 7, "body": index_body}]]
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": UNAVAILABLE,
                "confirmation_notes": ["handoff note"],
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert "handoff note" in result["findings"][0]["confirmation_notes"]
    handoff = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(_write(tmp_path, "handoff2.json", json.loads(second.stdout))),
        str(pages_path),
    )
    assert third.returncode == 0, third.stderr
    assert json.loads(second.stdout) == result
    assert json.loads(third.stdout) == result


def test_confirmation_note_survives_an_index_change(tmp_path: Path) -> None:
    """A retained confirmation note is not dropped when the index changes."""
    first_body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    first_pages = _write(
        tmp_path, "first.json", [[{"id": 7, "body": first_body}]]
    )
    first = _run_helper("rebuild", "--pr", "326", str(first_pages))
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    notes = result["findings"][0]["confirmation_notes"]
    assert notes[0].startswith("confirmed:")
    handoff = _write(tmp_path, "handoff.json", result)
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="pending"),)
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["findings"][0]["confirmation_notes"] == notes


def test_cli_find_reports_the_paginated_lookup() -> None:
    """The helper's find command speaks the documented JSON decision."""
    pages = [[], [{"id": 7, "body": _index(7).body}]]
    done = _run_helper("find", "--pr", "326", stdin=json.dumps(pages))
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result == {
        "action": UPDATE,
        "comment_id": 7,
        "matches": [7],
        "state": FOUND,
    }


def test_cli_find_passes_the_agreed_id_and_no_edit() -> None:
    """The find command forwards both selection options to the lookup."""
    pages = [[{"id": 7, "body": _index(7).body}, {"id": 8, "body": _index(8).body}]]
    agreed = _run_helper(
        "find", "--pr", "326", "--agreed-id", "8", stdin=json.dumps(pages)
    )
    assert agreed.returncode == 0, agreed.stderr
    assert json.loads(agreed.stdout)["comment_id"] == 8
    uneditable = _run_helper(
        "find", "--pr", "326", "--no-edit", stdin=json.dumps([[{"id": 7, "body": _index(7).body}]])
    )
    assert json.loads(uneditable.stdout)["action"] == COORDINATE


def test_cli_rebuild_reports_pending_drafts(tmp_path: Path) -> None:
    """The helper's rebuild command keeps unsent drafts pending."""
    pages = [[{"id": 7, "body": _index(7, rows=(_row(disposition=""),)).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(
        json.dumps(
            [{"body": "unposted"}, {"body": "posted", "published_url": CONFIRMATION}]
        ),
        encoding="utf-8",
    )
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["findings"][0]["disposition"] == UNKNOWN
    assert result["pending_drafts"] == [{"body": "unposted"}]
    assert result["lookup"]["state"] == FOUND


def test_cli_rebuild_passes_the_evidence_file(tmp_path: Path) -> None:
    """The rebuild command forwards retained evidence without inventing any."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(
        json.dumps([[{"id": 7, "body": _index(7, rows=(_row(),)).body}]]),
        encoding="utf-8",
    )
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(
        json.dumps([{"revision": BASE, "summary": "gates passed"}]),
        encoding="utf-8",
    )
    done = _run_helper(
        "rebuild", "--pr", "326", "--evidence", str(evidence_path), str(pages_path)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["evidence"] == [
        {"revision": BASE, "summary": "gates passed"}
    ]


def test_cli_rebuild_uses_the_agreed_id_and_reports_competing(tmp_path: Path) -> None:
    """Competing recovery fails unless the agreed index is supplied."""
    pages = [[{"id": 7, "body": _index(7).body}, {"id": 8, "body": _index(8).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    conflict = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert conflict.returncode == 2
    assert "competing" in conflict.stderr
    agreed = _run_helper(
        "rebuild", "--pr", "326", "--agreed-id", "8", str(pages_path)
    )
    assert agreed.returncode == 0, agreed.stderr
    assert json.loads(agreed.stdout)["lookup"]["comment_id"] == 8
    missing = _run_helper(
        "find", "--pr", "326", "--agreed-id", "99", str(pages_path)
    )
    assert json.loads(missing.stdout)["state"] == AGREED_MISSING
    missing_rebuild = _run_helper(
        "rebuild", "--pr", "326", "--agreed-id", "99", str(pages_path)
    )
    assert missing_rebuild.returncode == 2
    assert "agreed index ID" in missing_rebuild.stderr


def test_cli_confirmation_reports_each_state(tmp_path: Path) -> None:
    """The confirmation command evaluates recovered findings for one candidate."""
    pages = [[{"id": 7, "body": _index(7, rows=(
        _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
        _row(source=f"{SOURCE}-2", confirmation="pending"),
    )).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    confirmed = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert [item["state"] for item in json.loads(confirmed.stdout)] == [
        CONFIRMED,
        PENDING,
    ]
    retargeted = _run_helper(
        "confirmation", "--base", OTHER_BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert json.loads(retargeted.stdout)[0]["state"] == STALE


def test_cli_confirmation_reports_a_conflict(tmp_path: Path) -> None:
    """The confirmation command surfaces a differing auxiliary pair."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmation": CONFIRMATION,
                "github_confirmed_candidate": {
                    "base": OTHER_BASE,
                    "head": HEAD,
                },
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == CONFLICTED


def test_cli_confirmation_reads_retained_evidence_directly(tmp_path: Path) -> None:
    """The confirmation command reads retained pairs without a rebuild."""
    found = _write(
        tmp_path,
        "list-only.json",
        [
            {
                "source": SOURCE,
                "confirmation": UNAVAILABLE,
                "github_confirmations": [
                    {
                        "url": CONFIRMATION,
                        "candidate": {"base": BASE, "head": HEAD},
                    }
                ],
            }
        ],
    )
    done = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(found)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == CONFLICTED
    plain = _write(
        tmp_path,
        "plain.json",
        [{"source": SOURCE, "confirmation": UNAVAILABLE}],
    )
    done = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(plain)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == UNAVAILABLE
    exact = _write(
        tmp_path,
        "exact.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmations": [
                    {
                        "url": CONFIRMATION,
                        "candidate": {"base": BASE, "head": HEAD},
                    }
                ],
            }
        ],
    )
    done = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(exact)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == CONFIRMED


def test_cli_confirmation_outputs_the_label(tmp_path: Path) -> None:
    """Findings sharing a source remain distinguishable in the CLI output."""
    rows = (
        _row(label="(alpha)", confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
        _row(label="(beta)", confirmation="pending"),
    )
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=rows).body}]],
    )
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    confirmed = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert json.loads(confirmed.stdout) == [
        {
            "source": SOURCE,
            "label": "(alpha)",
            "state": CONFIRMED,
        },
        {
            "source": SOURCE,
            "label": "(beta)",
            "state": PENDING,
        },
    ]


@pytest.mark.parametrize(
    ("arguments", "payload", "message"),
    [
        (("find", "--pr", "326"), "{}", "expected a JSON list of comments"),
        (("find", "--pr", "326"), '[{"id": 1}, []]', "comment pages or a flat"),
        (("find", "--pr", "326"), '[[{"body": "x"}]]', "missing a numeric id"),
        (("rebuild", "--pr", "326"), "{}", "expected a JSON list of comments"),
        (("find",), "[]", "required"),
    ],
    ids=["non-list", "mixed-shapes", "missing-id", "rebuild-non-list", "missing-pr"],
)
def test_cli_rejects_malformed_input(
    arguments: tuple[str, ...], payload: str, message: str
) -> None:
    """Malformed input exits non-zero with a bounded diagnostic."""
    done = _run_helper(*arguments, stdin=payload)
    assert done.returncode != 0
    assert message in done.stderr


def test_cli_rebuild_accepts_github_findings_and_round_trips(tmp_path: Path) -> None:
    """A handoff rebuild reproduces findings and pending drafts exactly."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    drafts_path = _write(tmp_path, "drafts.json", [{"body": "unposted"}])
    findings_path = _write(
        tmp_path, "github-findings.json", [{"source": f"{SOURCE}-2"}]
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == json.loads(first.stdout)


def test_handoff_round_trip_preserves_auxiliary_evidence(
    tmp_path: Path,
) -> None:
    """A second recovery through the handoff keeps the supplied records."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index evidence"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "github-findings.json",
        [
            {
                "source": SOURCE,
                "evidence": "later evidence",
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == json.loads(first.stdout)


def test_handoff_preserves_earlier_evidence_when_the_index_changes(
    tmp_path: Path,
) -> None:
    """Changing the index between recoveries keeps the earlier evidence."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index A"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "github.json",
        [
            {
                "source": SOURCE,
                "evidence": "banner B",
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index C"),)).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    finding = json.loads(second.stdout)["findings"][0]
    assert finding["evidence"] == "index C"
    assert finding["github_evidence"] == ["index A", "banner B"]
    assert finding["github_confirmation"] == CONFIRMATION


def test_cli_keeps_list_only_evidence_conflicted(tmp_path: Path) -> None:
    """A pair held only in github_confirmations still needs reconciliation."""
    unavailable = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation="unavailable",
                ),
            ),
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "disposition": "fixed",
                "confirmation": "unavailable",
                "github_confirmations": [
                    {
                        "url": CONFIRMATION,
                        "candidate": {"base": BASE, "head": HEAD},
                    }
                ],
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(unavailable),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert any(
        "supplied auxiliary" in conflict for conflict in result["conflicts"]
    )
    assert result["findings"][0]["conflicted"] is True
    handoff = _write(tmp_path, "handoff.json", result)
    matching = _write(
        tmp_path,
        "matching.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}",
                ),
            ),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(matching),
    )
    assert second.returncode == 0, second.stderr
    ledger_path = _write(tmp_path, "ledger.json", json.loads(second.stdout))
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == CONFLICTED


def test_cli_round_trips_an_auxiliary_state(tmp_path: Path) -> None:
    """An auxiliary state such as pending is not encoded as a pair URL."""
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation="pending",
                ),
            ),
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "disposition": "fixed",
                "confirmation": "pending",
                "github_confirmation": "pending",
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(pages),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert result["findings"][0]["github_confirmations"] == []
    handoff = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(pages),
    )
    assert second.returncode == 0, second.stderr
    assert (
        json.loads(second.stdout)["findings"][0]["github_confirmation"]
        == "pending"
    )


@pytest.mark.parametrize(
    "confirmation",
    [f"{CONFIRMATION} (not confirmed)", "http-not-a-url"],
    ids=["suffixed", "malformed"],
)
def test_cli_rejects_an_unsupported_response_url(
    tmp_path: Path, confirmation: str
) -> None:
    """A confirmation that is not a response URL is rejected."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": confirmation,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 2
    assert "not a supported response URL" in done.stderr




def test_unavailable_index_does_not_restore_an_old_confirmation(
    tmp_path: Path,
) -> None:
    """An old handoff cannot restore a confirmation over `unavailable`."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="unavailable"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    rebuilt = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert rebuilt.returncode == 0, rebuilt.stderr
    result = json.loads(rebuilt.stdout)
    finding = result["findings"][0]
    assert finding["confirmation"] == UNAVAILABLE
    assert finding["github_confirmation"] == CONFIRMATION
    assert finding["conflicted"] is True
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=rebuilt.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        CONFLICTED
    )


def test_auxiliary_conflict_survives_an_index_update(tmp_path: Path) -> None:
    """A bound auxiliary observation against unavailable stays conflicted."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    result1 = json.loads(first.stdout)
    assert result1["findings"][0]["github_confirmation"] == CONFIRMATION
    handoff1 = _write(tmp_path, "handoff1.json", result1)
    unavailable_pages = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="unavailable"),)
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff1),
        str(unavailable_pages),
    )
    assert second.returncode == 0, second.stderr
    result2 = json.loads(second.stdout)
    assert result2["findings"][0]["confirmation"] == UNAVAILABLE
    assert result2["findings"][0]["conflicted"] is True
    assert any(
        "supplied auxiliary" in conflict for conflict in result2["conflicts"]
    )
    handoff2 = _write(tmp_path, "handoff2.json", result2)
    confirmed_pages = _write(
        tmp_path,
        "confirmed.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
        ).body}]],
    )
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff2),
        str(confirmed_pages),
    )
    assert third.returncode == 0, third.stderr
    assert json.loads(third.stdout)["findings"][0]["conflicted"] is True
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=third.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        CONFLICTED
    )


def test_confirmation_conflict_survives_an_index_update(tmp_path: Path) -> None:
    """An unresolved conflict remains effective after the index catches up."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmation": CONFIRMATION,
                "github_confirmed_candidate": {
                    "base": OTHER_BASE,
                    "head": HEAD,
                },
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert result["findings"][0]["conflicted"] is True
    handoff_path = _write(tmp_path, "handoff.json", result)
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=second.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        CONFLICTED
    )


def test_handoff_preserves_competing_request_conflicts(tmp_path: Path) -> None:
    """A competing request conflict survives another rebuild."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation=f"pending: {REQUEST}"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "request": REQUEST_ALT}],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert any(
        "competing request links" in conflict
        for conflict in result["conflicts"]
    )
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


def test_handoff_retains_an_unbound_response(tmp_path: Path) -> None:
    """An unbound response URL survives a handoff without confirming."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "confirmation": CONFIRMATION}],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    finding = result["findings"][0]
    assert finding["confirmation"] == PENDING
    assert finding["github_confirmation"] == CONFIRMATION
    assert finding["github_confirmed_candidate"] is None
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


def test_handoff_reports_competing_supplied_confirmations(
    tmp_path: Path,
) -> None:
    """Conflicting supplied responses are preserved and reported, not dropped."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    handoff_path = _write(
        tmp_path,
        "handoff.json",
        [
            {
                "source": SOURCE,
                "confirmation": f"{CONFIRMATION}-new",
                "confirmed_candidate": {"base": OTHER_BASE, "head": HEAD},
                "github_confirmation": f"{CONFIRMATION}-old",
                "github_confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    finding = result["findings"][0]
    assert finding["github_confirmation"] == f"{CONFIRMATION}-new"
    conflict = next(
        conflict
        for conflict in result["conflicts"]
        if "competing supplied confirmations" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


@pytest.mark.parametrize(
    "confirmation",
    ["", PENDING, f"pending: {REQUEST}"],
    ids=["empty", "pending", "pending-with-request"],
)
def test_cli_rejects_a_contradictory_confirmation(
    tmp_path: Path, confirmation: str
) -> None:
    """A state or empty response with a candidate is rejected, not confirmed."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": confirmation,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 2
    assert "contradictory" in done.stderr


def test_cli_rejects_a_non_object_draft_record(tmp_path: Path) -> None:
    """A non-object draft is reported rather than silently dropped."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps([]), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(json.dumps(["junk"]), encoding="utf-8")
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 2
    assert "draft record" in done.stderr


def test_cli_rejects_a_non_list_drafts_file(tmp_path: Path) -> None:
    """A drafts document that is not a list is reported, not ignored."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps([]), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(json.dumps({}), encoding="utf-8")
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 2
    assert "expected a JSON list of drafts" in done.stderr


def test_cli_confirmation_ignores_an_auxiliary_pending_state(
    tmp_path: Path,
) -> None:
    """A pending auxiliary state beside a bound response still confirms."""
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmation": PENDING,
            }
        ],
    )
    done = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(findings)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == CONFIRMED
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
            ),
        ).body}]],
    )
    rebuilt = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(pages),
    )
    assert rebuilt.returncode == 0, rebuilt.stderr
    ledger_path = _write(
        tmp_path, "ledger.json", json.loads(rebuilt.stdout)
    )
    again = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert again.returncode == 0, again.stderr
    assert json.loads(again.stdout)[0]["state"] == CONFIRMED


def test_cli_find_and_confirmation_do_not_write(tmp_path: Path) -> None:
    """The read-only commands create no output files."""
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "confirmation": "unavailable"}],
    )
    def snapshot() -> dict[str, tuple[int, bytes]]:
        """Return each temporary file's modification time and content."""
        return {
            path.name: (path.stat().st_mtime_ns, path.read_bytes())
            for path in tmp_path.iterdir()
        }

    before = snapshot()
    found = _run_helper("find", "--pr", "326", str(pages))
    assert found.returncode == 0, found.stderr
    confirmed = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(findings)
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert snapshot() == before


def test_cli_serialized_handoff_clears_a_missing_row(
    tmp_path: Path,
) -> None:
    """A clean missing-row finding confirms after the exact row returns."""
    empty = _write(
        tmp_path,
        "empty.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(empty),
    )
    assert first.returncode == 0, first.stderr
    first_result = json.loads(first.stdout)
    assert first_result["findings"][0]["missing_index_row"] is True
    handoff = _write(
        tmp_path, "handoff.json", {"findings": first_result["findings"]}
    )
    restored = _write(
        tmp_path,
        "restored.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
            ),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(restored),
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert second_result["findings"][0]["missing_index_row"] is False
    assert second_result["findings"][0]["conflicted"] is False
    ledger_path = _write(tmp_path, "ledger.json", second_result)
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == CONFIRMED


def test_cli_serialized_handoff_keeps_a_persisted_conflict(
    tmp_path: Path,
) -> None:
    """A persisted conflict survives a missing row and restored exact pair."""
    unavailable = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation="unavailable"),),
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(unavailable),
    )
    assert first.returncode == 0, first.stderr
    first_result = json.loads(first.stdout)
    assert first_result["findings"][0]["conflicted"] is True
    handoff = _write(
        tmp_path, "handoff.json", {"findings": first_result["findings"]}
    )
    empty = _write(
        tmp_path,
        "empty.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(empty),
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert second_result["findings"][0]["missing_index_row"] is True
    assert second_result["findings"][0]["conflicted"] is True
    handoff2 = _write(
        tmp_path, "handoff2.json", {"findings": second_result["findings"]}
    )
    restored = _write(
        tmp_path,
        "restored.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
            ),
        ).body}]],
    )
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff2),
        str(restored),
    )
    assert third.returncode == 0, third.stderr
    third_result = json.loads(third.stdout)
    assert third_result["findings"][0]["missing_index_row"] is False
    assert third_result["findings"][0]["conflicted"] is True
    assert third_result["conflicts"] == []
    ledger_path = _write(tmp_path, "ledger.json", third_result)
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == CONFLICTED


def test_in_process_read_commands_make_no_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: object
) -> None:
    """The in-process find and confirmation commands open no socket."""
    import socket

    def refuse(*args: object, **kwargs: object) -> None:
        """Fail the test if any code attempts a network connection."""
        raise AssertionError("network call attempted")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "confirmation": "unavailable"}],
    )
    assert review_index.main(["find", "--pr", "326", str(pages)]) == 0
    assert (
        review_index.main(
            [
                "confirmation",
                "--base",
                BASE,
                "--head",
                HEAD,
                str(findings),
            ]
        )
        == 0
    )
    capsys.readouterr()
