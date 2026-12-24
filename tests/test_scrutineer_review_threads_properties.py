"""Property tests for ``scrutineer-review-threads`` paging.

Hypothesis draws chains of pages for the outer connection and for each thread's
comments, with cursors that are empty or go back, flags that are not booleans
and threads of either state. Every ``gh`` here is a fake.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import typing as typ
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from test_scrutineer_scripts import _review_threads

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

#: A cursor that never ends is stopped by the fake as a rate limit (exit 4),
#: so it cannot pass for the incomplete collection (exit 5) expected of it.
_CALL_CAP = (
    '[ "$(grep -c "^api graphql" "$FAKE_DIR/invocations.log")" -le 20 ] '
    "|| { echo 'HTTP 429: rate limit' >&2; exit 1; }\n"
)


@dataclasses.dataclass(frozen=True)
class _Chain:
    """One connection: its number of pages and what is wrong, if anything."""

    pages: int
    fault: str = ""
    at: int = 0
    back_to: int = 0

    def info(self, name: str, page: int) -> dict[str, object]:
        """Return the ``pageInfo`` of one page of the connection ``name``."""
        more = page < self.pages - 1
        cursor = f"{name}p{page + 1}" if more else ""
        if page != self.at or not self.fault:
            return {"hasNextPage": more, "endCursor": cursor}
        if self.fault == "flag":
            return {"hasNextPage": "false", "endCursor": cursor}
        if self.fault == "empty":
            return {"hasNextPage": True, "endCursor": ""}
        return {"hasNextPage": True, "endCursor": f"{name}p{self.back_to}"}


@st.composite
def _chains(draw: st.DrawFn) -> _Chain:
    """Draw a connection that is usually sound."""
    pages = draw(st.integers(1, 3))
    fault = draw(st.sampled_from(["", "", "", "", "flag", "empty", "back"]))
    at = draw(st.integers(0, pages - 1))
    # Going back needs an earlier cursor to go back to: page 0 had none.
    if fault == "back" and at == 0:
        fault = "empty"
    back_to = draw(st.integers(1, at)) if fault == "back" else 0
    return _Chain(pages, fault, at, back_to)


#: Each thread is its ``isResolved`` value and its comment connection.
_THREADS = st.tuples(
    st.sampled_from([False, False, False, True, "false", None]), _chains()
)


def _nodes(name: str, chain: _Chain, page: int) -> dict[str, object]:
    """Return one page of one thread's comments, two to a page."""
    return {
        "nodes": [{"body": f"{name}-{page}-{n}"} for n in range(2)],
        "pageInfo": chain.info(name, page),
    }


def _pages(outer: _Chain, threads: list[tuple[object, _Chain]]) -> dict[str, str]:
    """Return every page, keyed by the cursor that asks for it."""
    pages = {}
    nodes = []
    for number, (resolved, chain) in enumerate(threads):
        name = f"T{number}"
        nodes.append(
            {"id": name, "isResolved": resolved, "comments": _nodes(name, chain, 0)}
        )
        for page in range(1, chain.pages):
            pages[f"{name}p{page}"] = {
                "data": {"node": {"comments": _nodes(name, chain, page)}}
            }
    for page in range(outer.pages):
        connection = {
            "nodes": nodes[page :: outer.pages],
            "pageInfo": outer.info("O", page),
        }
        pages[f"Op{page}" if page else "first"] = {
            "data": {"repository": {"pullRequest": {"reviewThreads": connection}}}
        }
    return {key: json.dumps(page) for key, page in pages.items()}


def _in_order(outer: _Chain, threads: list[typ.Any]) -> list[tuple[int, typ.Any]]:
    """Return the threads with their numbers, in the order the pages give them."""
    numbered = list(enumerate(threads))
    return [t for page in range(outer.pages) for t in numbered[page :: outer.pages]]


@settings(deadline=None, max_examples=25)
@example(outer=_Chain(3, "back", 2, 1), threads=[])
@example(outer=_Chain(1), threads=[(False, _Chain(3, "back", 2, 1))])
@example(outer=_Chain(2), threads=[(False, _Chain(3)), (True, _Chain(2, "empty"))])
@given(outer=_chains(), threads=st.lists(_THREADS, max_size=3))
def test_a_collection_is_complete_only_when_every_connection_ends(
    outer: _Chain, threads: list[tuple[object, _Chain]]
) -> None:
    """Unresolved threads come out whole and in order, or the run is exit 5."""
    ordered = _in_order(outer, threads)
    sound = not outer.fault and all(
        resolved is True or (resolved is False and not chain.fault)
        for _, (resolved, chain) in ordered
    )
    with tempfile.TemporaryDirectory() as directory:
        completed, bundle = _review_threads(
            Path(directory), _pages(outer, threads), _CALL_CAP
        )
        call = Path(
            (bundle / "review-threads-latest").read_text(encoding="utf-8").strip()
        )
        result = call / "unresolved-threads.json"
        collected = (
            json.loads(result.read_text(encoding="utf-8")) if result.exists() else None
        )

        assert completed.returncode == (0 if sound else 5), outcome(
            Path(directory), completed
        )
        if not sound:
            assert "collection=incomplete" in completed.stdout, outcome(
                Path(directory),
                completed,
                "an unsound collection must report collection=incomplete: "
                f"{completed.stdout}",
            )
            assert collected is None, outcome(
                Path(directory),
                completed,
                "an unsound collection must not write unresolved-threads.json",
            )
            return
        assert "collection=complete" in completed.stdout, outcome(
            Path(directory),
            completed,
            f"a sound collection must report collection=complete: {completed.stdout}",
        )
        assert [
            (thread["id"], [c["body"] for c in thread["comments"]["nodes"]])
            for thread in collected
        ] == [
            (
                f"T{number}",
                [f"T{number}-{p}-{n}" for p in range(chain.pages) for n in (0, 1)],
            )
            for number, (resolved, chain) in ordered
            if resolved is False
        ], outcome(
            Path(directory),
            completed,
            f"unresolved threads must come out whole and in order: {collected!r}",
        )
