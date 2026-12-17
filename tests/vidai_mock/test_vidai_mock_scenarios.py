"""Behavioural checks of the skill's scripted scenario playback claims.

The module starts one binary with ``--config-dir`` pointing at
``tests/fixtures/vidai_mock/config``, whose ``demo`` provider opts in to
scenarios. Streamed replies are read from the raw chunked framing so the
scenarios can assert on individual HTTP chunks, on arrival times, and on
whether the body ended with its terminating chunk.

Timing assertions are lower bounds with a generous upper bound: a loaded CI
runner can only make an interval longer, never shorter than the scripted
delay.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import typing as typ

import pytest
from pytest_bdd import parsers, scenarios, then, when

from vidai_support import FIXTURE_CONFIG, MockServer, StreamedResponse, running_server, streamed

SCENARIO_DIR = FIXTURE_CONFIG / "scenarios" / "demo"
DIRECTIVE_PREFIX = ":vidai-"
HAZARD_ATTEMPTS = 20

scenarios("features/vidai_mock_scenarios.feature")


@pytest.fixture(scope="module")
def server(pinned_binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[MockServer]:
    """Run one binary whose ``--config-dir`` holds the demo scenario provider."""
    with running_server(
        pinned_binary,
        tmp_path_factory.mktemp("vidai-scenarios"),
        ["--config-dir", str(FIXTURE_CONFIG)],
    ) as running:
        yield running


def _event_blocks(response: StreamedResponse) -> list[str]:
    """Return the blank-line separated blocks of the body that are events."""
    return [block for block in response.text.split("\n\n") if block.startswith("event:")]


def _script_without_directives(case: str) -> str:
    """Return a scenario file as it should appear on the wire."""
    lines = (SCENARIO_DIR / f"{case}.sse").read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(line for line in lines if not line.startswith(DIRECTIVE_PREFIX))


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #


@when(parsers.parse('I stream a POST to "{path}" with the JSON body {count:d} times'))
def _stream_repeatedly(
    server: MockServer, context: dict[str, typ.Any], path: str, count: int, docstring: str
) -> None:
    """Repeat one streaming request, recording each reply or its absence.

    A connection dropped before any response byte is recorded as ``None``,
    which is how a cut that discarded everything looks to a client.
    """
    attempts: list[StreamedResponse | None] = []
    for _ in range(count):
        try:
            attempts.append(
                server.stream(
                    "POST", path, body=json.loads(docstring), headers=context["headers"]
                )
            )
        except EOFError:
            attempts.append(None)
    context["attempts"] = attempts


# --------------------------------------------------------------------------- #
# Then
# --------------------------------------------------------------------------- #


@then(parsers.parse("the stream delivered {count:d} events"))
def _delivered_events(context: dict[str, typ.Any], count: int) -> None:
    """The body holds exactly ``count`` whole events."""
    assert len(_event_blocks(streamed(context))) == count


@then(parsers.parse("the second event arrived between {low:g} and {high:g} seconds after the first"))
def _spacing(context: dict[str, typ.Any], low: float, high: float) -> None:
    """The gap between the first two chunks is at least the scripted delay.

    A late runner lengthens the gap but cannot shorten it below the delay, so
    only the lower bound is tight; the upper bound just catches a hang.
    """
    chunks = streamed(context).chunks
    assert len(chunks) >= 2, f"expected two chunks, got {len(chunks)}"
    gap = chunks[1].at - chunks[0].at
    assert low <= gap <= high, f"gap between events was {gap:.3f}s, expected {low}-{high}s"


@then("the stream ended without its terminating chunk")
def _stream_dropped(context: dict[str, typ.Any]) -> None:
    """The connection was dropped, not closed with a zero-length chunk."""
    assert not streamed(context).complete


@then("the event line and the data line of the content_block_delta event are separate HTTP chunks")
def _split_chunks(context: dict[str, typ.Any]) -> None:
    """The directive turned one event into two HTTP chunks."""
    chunks = [chunk.data for chunk in streamed(context).chunks]
    event_index = chunks.index(b"event: content_block_delta\n")
    assert chunks[event_index + 1].startswith(b'data: {"type":"content_block_delta"}')


@then("every HTTP chunk ends at a line boundary")
def _chunks_end_on_lines(context: dict[str, typ.Any]) -> None:
    """No chunk stops part-way through a line."""
    for chunk in streamed(context).chunks:
        assert chunk.data.endswith(b"\n"), f"chunk ends inside a line: {chunk.data!r}"


@then("the body is exactly the scenario file with its directives removed")
def _body_matches_script(context: dict[str, typ.Any]) -> None:
    """Whole lines, in order, are what reached the wire."""
    assert streamed(context).text == _script_without_directives("split")


@then(parsers.parse('the body contains the line "{line}"'))
def _contains_line(context: dict[str, typ.Any], line: str) -> None:
    """A comment line was sent as written."""
    assert line in streamed(context).text.splitlines()


@then("the body contains no vidai directive")
def _no_directives(context: dict[str, typ.Any]) -> None:
    """Directive lines are consumed by the server, never sent."""
    body = streamed(context).text
    assert body, "the stream carried no body to inspect"
    assert DIRECTIVE_PREFIX not in body


@then(parsers.parse('the stream header "{name}" is "{value}"'))
def _stream_header(context: dict[str, typ.Any], name: str, value: str) -> None:
    """The streamed reply carries the header with this exact value."""
    assert streamed(context).headers.get(name.lower()) == value


@then("the stream body is JSON")
def _stream_body_json(context: dict[str, typ.Any], docstring: str) -> None:
    """The whole reply body decodes to the expected document."""
    assert json.loads(streamed(context).text) == json.loads(docstring)


@then("at least one attempt lost the event before the cut")
def _hazard(context: dict[str, typ.Any]) -> None:
    """Without a delay the cut can discard the event written just before it.

    On 0.5.0 it reproduces on every attempt: the connection is dropped before
    even the response head. The scenario asserts only "at least one", which is
    what the skill claims ("can discard"), so it holds on a faster or slower
    host. A release that fixes the hazard fails here, which is the signal to
    update the skill.
    """
    attempts: list[StreamedResponse | None] = context["attempts"]
    assert len(attempts) == HAZARD_ATTEMPTS
    lost = [
        attempt
        for attempt in attempts
        if attempt is None or not _event_blocks(attempt)
    ]
    assert lost, f"the event survived the cut on all {HAZARD_ATTEMPTS} attempts"
