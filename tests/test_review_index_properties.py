"""Property tests for the shipped review-index helper.

The helper's decisions must not depend on how GitHub splits comments into
pages, a confirmation must bind exactly to its base/head pair, and recovery
must keep exactly the drafts that have no published permalink. The example
tables in `test_review_index_parsing.py` pin the named cases; these properties
check the same invariants across generated partitions and records.
"""

from __future__ import annotations

from hypothesis import assume, given, settings, strategies as st

from review_index_test_support import review_index


SAFE_TEXT = st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", max_size=20)
ORDINARY = st.builds(
    review_index.Comment,
    id=st.integers(min_value=1, max_value=10**6),
    body=SAFE_TEXT,
)
HEX = st.from_regex(r"[0-9a-f]{7,40}", fullmatch=True)
URL = "https://example.test/pull/326#issuecomment-9"


def _index_body(rows: tuple[str, ...]) -> str:
    """Render an index comment body with the documented table header."""
    table = (
        "| Finding | Disposition | Evidence or follow-up | Confirmation |\n"
        "| --- | --- | --- | --- |\n"
    )
    return "<!-- pr-review-index -->\nPR: #326\n" + table + "".join(
        f"{row}\n" for row in rows
    )


def _marker(comment_id: int, pr_number: int) -> object:
    """Build one index comment for a PR number."""
    return review_index.Comment(
        id=comment_id,
        body=f"<!-- pr-review-index -->\nPR: #{pr_number}\n",
    )


@settings(max_examples=50, deadline=None)
@given(
    count=st.integers(min_value=0, max_value=3),
    pr_number=st.integers(min_value=1, max_value=10**6),
    others=st.lists(ORDINARY, max_size=4),
    boundaries=st.lists(st.booleans(), max_size=8),
)
def test_page_partition_preserves_the_located_index(
    count: int,
    pr_number: int,
    others: list[object],
    boundaries: list[bool],
) -> None:
    """Splitting a list that contains matching markers changes no decision."""
    markers = [_marker(10**6 + index, pr_number) for index in range(count)]
    comments = [*markers, *others]
    pages: list[list[object]] = []
    current: list[object] = []
    for index, comment in enumerate(comments):
        current.append(comment)
        if index < len(boundaries) and boundaries[index]:
            pages.append(current)
            current = []
    pages.append(current)
    flat = review_index.find_index((tuple(comments),), pr_number)
    split = review_index.find_index(
        tuple(tuple(page) for page in pages), pr_number
    )
    assert (flat.state, flat.action) == (split.state, split.action), (
        "splitting the same comments into pages changed the lookup decision"
    )
    expected = {
        0: (review_index.ABSENT, review_index.CREATE),
        1: (review_index.FOUND, review_index.UPDATE),
    }.get(count, (review_index.COMPETING, review_index.COORDINATE))
    assert (flat.state, flat.action) == expected, (
        f"marker count {count} selected {flat.state}/{flat.action}"
    )


@settings(max_examples=50, deadline=None)
@given(
    count=st.integers(min_value=0, max_value=4),
    pr_number=st.integers(min_value=1, max_value=10**6),
    other_pr=st.integers(min_value=1, max_value=10**6),
)
def test_marker_count_selects_absent_found_or_competing(
    count: int, pr_number: int, other_pr: int
) -> None:
    """Only complete PR identities count, and their number selects the state."""
    assume(other_pr != pr_number)
    comments = [_marker(index + 1, pr_number) for index in range(count)]
    comments += [_marker(100 + index, other_pr) for index in range(3)]
    lookup = review_index.find_index((tuple(comments),), pr_number)
    expected = {
        0: (review_index.ABSENT, review_index.CREATE),
        1: (review_index.FOUND, review_index.UPDATE),
    }.get(count, (review_index.COMPETING, review_index.COORDINATE))
    assert (lookup.state, lookup.action) == expected, (
        f"marker count {count} selected {lookup.state}/{lookup.action}"
    )


@settings(max_examples=50, deadline=None)
@given(base=HEX, head=HEX, other_base=HEX, other_head=HEX)
def test_confirmation_binds_only_its_candidate_pair(
    base: str, head: str, other_base: str, other_head: str
) -> None:
    """A confirmation is confirmed only for its own base and head."""
    candidate = review_index.Candidate(base, head)
    finding = review_index.Finding(
        URL,
        confirmation=URL,
        confirmed_candidate=candidate,
    )
    assert (
        review_index.confirmation_state(finding, candidate)
        == review_index.CONFIRMED
    ), "the identical candidate pair must be confirmed"
    assume(other_base != base)
    retargeted = review_index.Candidate(other_base, head)
    assert (
        review_index.confirmation_state(finding, retargeted)
        == review_index.STALE
    ), "a changed base must make the confirmation stale"
    assume(other_head != head)
    reheaded = review_index.Candidate(base, other_head)
    assert (
        review_index.confirmation_state(finding, reheaded)
        == review_index.STALE
    ), "a changed head must make the confirmation stale"


@settings(max_examples=50, deadline=None)
@given(
    drafts=st.lists(
        st.builds(
            review_index.Draft,
            body=st.text(max_size=20),
            published_url=st.none() | st.just(URL),
        ),
        max_size=6,
    )
)
def test_rebuild_keeps_exactly_the_unpublished_drafts(
    drafts: list[object],
) -> None:
    """Pending drafts are exactly the drafts without a published permalink."""
    ledger = review_index.rebuild_ledger(
        review_index.find_index((), 326), drafts, ()
    )
    assert ledger.pending_drafts == tuple(
        draft for draft in drafts if draft.published_url is None
    ), "pending drafts must be exactly the unpublished drafts"


@settings(max_examples=50, deadline=None)
@given(
    dispositions=st.lists(
        st.sampled_from(["fixed", "rejected", "deferred", "unknown", ""]),
        max_size=5,
    )
)
def test_rebuild_preserves_every_published_disposition(
    dispositions: list[str],
) -> None:
    """An index rebuild keeps each published disposition, including unknown."""
    rows = tuple(
        f"| {URL}-{index} | {disposition} | evidence | pending |"
        for index, disposition in enumerate(dispositions)
    )
    index = review_index.Comment(id=9, body=_index_body(rows))
    lookup = review_index.find_index(((index,),), 326)
    ledger = review_index.rebuild_ledger(lookup, (), ())
    assert [finding.disposition for finding in ledger.findings] == [
        disposition or review_index.UNKNOWN for disposition in dispositions
    ], "rebuild must preserve every published disposition"