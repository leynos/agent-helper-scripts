#!/usr/bin/env python3
"""Locate, recover and reconcile the published pull-request review index.

The ``pr-babysitting`` skill keeps one maintained issue comment as the
published review index and a local scratch ledger for coordination. This
entry point performs the mechanical part an agent would otherwise re-derive:
locate the one index comment across paginated GitHub comment pages, decide
whether to create, update or coordinate, rebuild a lost ledger from the index
table, and report whether a confirmation still covers the candidate under
assessment.

Input uses the JSON shapes GitHub's issue-comment API returns, so this adds no
new serialization. The helper never posts or edits anything. Feed it the
output of ``gh api --paginate --slurp .../issues/<n>/comments`` and apply the
result through the documented comment routes.

The Markdown and GitHub adaptation lives in :mod:`review_index_github`, the
JSON records in :mod:`review_index_records`, the reconciliation policy in
:mod:`review_index_domain`, and conflict messages in
:mod:`review_index_messages`. The names below are re-exported so callers and
tests keep one import surface.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import sys

from review_index_domain import (
    ABSENT,
    AGREED_MISSING,
    COMPETING,
    CONFIRMED,
    CONFLICTED,
    COORDINATE,
    CREATE,
    FOUND,
    PENDING,
    STALE,
    UNAVAILABLE,
    UNKNOWN,
    UPDATE,
    Candidate,
    Comment,
    ConfirmationPair,
    Draft,
    Finding,
    IndexLookup,
    LocalEvidence,
    RecoveredLedger,
    _competing_supplied_conflict,
    _differing_conflict,
    _merge_confirmation,
    _merge_disposition,
    _merge_evidence,
    _merge_notes,
    _merge_pair,
    _merge_request,
    _retained_aux_conflict,
    _supplied_pair,
    _unavailable_conflict,
    confirmation_state,
    merge_findings,
)
from review_index_github import (
    _cells,
    _row_finding,
    find_index,
    parse_index_table,
    rebuild_ledger,
)
from review_index_messages import _format_conflict
from review_index_records import (
    _candidate_field,
    _comment_pages,
    _conflicts,
    _drafts,
    _evidence,
    _findings,
    _ledger_payload,
    _lookup_payload,
    _notes_field,
)

# Re-exported helper surface for callers and tests.
__all__ = (
    "ABSENT",
    "AGREED_MISSING",
    "COMPETING",
    "CONFIRMED",
    "CONFLICTED",
    "COORDINATE",
    "CREATE",
    "FOUND",
    "PENDING",
    "STALE",
    "UNAVAILABLE",
    "UNKNOWN",
    "UPDATE",
    "Candidate",
    "Comment",
    "ConfirmationPair",
    "Draft",
    "Finding",
    "IndexLookup",
    "LocalEvidence",
    "RecoveredLedger",
    "_candidate_field",
    "_cells",
    "_comment_pages",
    "_competing_supplied_conflict",
    "_conflicts",
    "_differing_conflict",
    "_drafts",
    "_evidence",
    "_findings",
    "_format_conflict",
    "_ledger_payload",
    "_lookup_payload",
    "_merge_confirmation",
    "_merge_disposition",
    "_merge_evidence",
    "_merge_notes",
    "_merge_pair",
    "_merge_request",
    "_notes_field",
    "_retained_aux_conflict",
    "_row_finding",
    "_supplied_pair",
    "_unavailable_conflict",
    "confirmation_state",
    "find_index",
    "merge_findings",
    "parse_index_table",
    "rebuild_ledger",
)


def _read_json(source: str) -> object:
    """Read one JSON document from a path, or from standard input for ``-``."""
    if source == "-":
        return json.load(sys.stdin)
    return json.loads(Path(source).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    """Run one lookup, recovery or confirmation command and print its JSON."""
    parser = argparse.ArgumentParser(
        prog="review_index.py",
        description="Locate or recover the published PR review index.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("find", help="Locate the maintained index.")
    find.add_argument("--pr", type=int, required=True)
    find.add_argument("--agreed-id", type=int)
    find.add_argument("--no-edit", action="store_true")
    find.add_argument("pages", nargs="?", default="-")

    rebuild = commands.add_parser("rebuild", help="Rebuild a lost local ledger.")
    rebuild.add_argument("--pr", type=int, required=True)
    rebuild.add_argument("--agreed-id", type=int)
    rebuild.add_argument("--drafts")
    rebuild.add_argument("--evidence")
    rebuild.add_argument("--github-findings")
    rebuild.add_argument("pages", nargs="?", default="-")

    confirm = commands.add_parser(
        "confirmation", help="Report confirmation state for recovered findings."
    )
    confirm.add_argument("--base", required=True)
    confirm.add_argument("--head", required=True)
    confirm.add_argument("findings", nargs="?", default="-")

    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "confirmation":
            candidate = Candidate(arguments.base, arguments.head)
            states = [
                {
                    "source": finding.source,
                    "label": finding.label,
                    "state": confirmation_state(finding, candidate),
                }
                for finding in _findings(_read_json(arguments.findings))
            ]
            print(json.dumps(states, indent=2, sort_keys=True))
            return 0
        pages = _comment_pages(_read_json(arguments.pages))
        if arguments.command == "find":
            lookup = find_index(
                pages,
                arguments.pr,
                agreed_comment_id=arguments.agreed_id,
                can_edit=not arguments.no_edit,
            )
            print(json.dumps(_lookup_payload(lookup), indent=2, sort_keys=True))
            return 0
        lookup = find_index(
            pages, arguments.pr, agreed_comment_id=arguments.agreed_id
        )
        drafts = (
            _drafts(_read_json(arguments.drafts)) if arguments.drafts else ()
        )
        evidence = (
            _evidence(_read_json(arguments.evidence))
            if arguments.evidence
            else ()
        )
        github_payload = (
            _read_json(arguments.github_findings)
            if arguments.github_findings
            else None
        )
        github_findings = (
            _findings(github_payload)
            if github_payload is not None
            else ()
        )
        prior_conflicts = (
            _conflicts(github_payload)
            if github_payload is not None
            else ()
        )
        ledger = rebuild_ledger(
            lookup,
            drafts,
            evidence,
            github_findings,
            prior_conflicts,
        )
        payload = _ledger_payload(ledger)
        payload["lookup"] = _lookup_payload(lookup)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError) as error:
        print(f"review_index: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
