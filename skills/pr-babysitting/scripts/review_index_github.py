#!/usr/bin/env python3
"""Select the published review-index comment from GitHub comment pages.

The adapter owns comment selection and the index marker. It delegates
Markdown parsing to :mod:`review_index_parser` and recovery policy to
:mod:`review_index_recovery`.
"""

from __future__ import annotations

from collections.abc import Sequence
import re

from review_index_parser import _outside_fences
from review_index_types import (
    ABSENT,
    AGREED_MISSING,
    COMPETING,
    COORDINATE,
    CREATE,
    FOUND,
    UPDATE,
    Comment,
    IndexLookup,
)


INDEX_MARKER = "<!-- pr-review-index -->"
_PR_LINE = re.compile(r"(?m)^[ \t]*PR:[ \t]*#([0-9]+)[ \t]*$")


def has_index_marker(body: str) -> bool:
    """Return whether a comment carries the marker as a standalone line.

    Parameters
    ----------
    body : str
        Candidate issue-comment body.

    Returns
    -------
    bool
        True when a line outside fenced code blocks, ignoring surrounding
        whitespace, is exactly the documented index marker. An inline
        quotation inside prose is not a marker.
    """
    return any(
        line.strip() == INDEX_MARKER
        for line in _outside_fences(body).splitlines()
    )


def names_pull_request(body: str, pr_number: int) -> bool:
    """Return whether an index body's own metadata names this pull request.

    Parameters
    ----------
    body : str
        Candidate index comment body.
    pr_number : int
        Pull request number the lookup is for.

    Returns
    -------
    bool
        True when a ``PR: #<number>`` metadata line names the same number.
        Matching captures complete digit runs, so ``#326`` does not adopt an
        index for ``#3260``. Links in evidence rows are not metadata: an index
        for one PR can cite findings on another without claiming to be that
        PR's index.
    """
    return any(
        int(match.group(1)) == pr_number for match in _PR_LINE.finditer(body)
    )


def find_index(
    pages: Sequence[Sequence[Comment]],
    pr_number: int,
    *,
    agreed_comment_id: int | None = None,
    can_edit: bool = True,
) -> IndexLookup:
    """Select the maintained index across paginated comments, or say why not.

    Parameters
    ----------
    pages : Sequence[Sequence[Comment]]
        Issue-comment pages in API order.
    pr_number : int
        Pull request number the index must name.
    agreed_comment_id : int | None, optional
        Comment ID agreed with the current index owner. Defaults to None.
    can_edit : bool, optional
        Whether the current identity may edit the selected comment. Defaults
        to true.

    Returns
    -------
    IndexLookup
        The selected index and the action to take. Competing or uneditable
        indexes return ``coordinate`` rather than allowing a duplicate.
    """
    comments = [comment for page in pages for comment in page]
    indexes = [
        comment
        for comment in comments
        if has_index_marker(comment.body)
        and names_pull_request(_outside_fences(comment.body), pr_number)
    ]
    if agreed_comment_id is not None:
        agreed = [comment for comment in indexes if comment.id == agreed_comment_id]
        if len(agreed) == 1:
            return _found_lookup(agreed[0], indexes, can_edit)
        return IndexLookup(AGREED_MISSING, COORDINATE, None, tuple(indexes))
    if not indexes:
        return IndexLookup(ABSENT, CREATE, None, ())
    if len(indexes) > 1:
        return IndexLookup(COMPETING, COORDINATE, None, tuple(indexes))
    return _found_lookup(indexes[0], indexes, can_edit)


def _found_lookup(
    comment: Comment,
    indexes: Sequence[Comment],
    can_edit: bool,
) -> IndexLookup:
    """Return the lookup for one selected index and its edit decision."""
    return IndexLookup(
        FOUND,
        UPDATE if can_edit else COORDINATE,
        comment,
        tuple(indexes),
    )