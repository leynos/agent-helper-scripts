"""Behavioural checks of the skill's scripted scenario playback claims.

The module starts one binary with ``--config-dir`` pointing at
``tests/fixtures/vidai_mock/config``, whose ``demo`` provider opts in to
scenarios. Streamed replies are read from the raw chunked framing so the
scenarios can assert on individual HTTP chunks, on arrival times, and on
whether the body ended with its terminating chunk.

Timing assertions measure from request start to event consumption. Reader
descheduling can buffer multiple chunks, so their read timestamps do not
measure the server's interval between events.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import re
import typing as typ

import pytest
from pytest_bdd import parsers, scenarios, then, when

from vidai_support import (
    FIXTURE_CONFIG,
    Chunk,
    MockServer,
    StreamedResponse,
    running_server,
    streamed,
)

SCENARIO_DIR = FIXTURE_CONFIG / "scenarios" / "demo"
DIRECTIVE_PREFIX = ":vidai-"
HAZARD_ATTEMPTS = 20

scenarios("features/vidai_mock_scenarios.feature")


@pytest.fixture(scope="module")
def server(pinned_binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[MockServer]:
    """Run one binary whose ``--config-dir`` holds the demo scenario provider.

    Parameters
    ----------
    pinned_binary : Path
        Digest-verified VidaiMock executable.
    tmp_path_factory : pytest.TempPathFactory
        Factory for this module's isolated server directory.

    Yields
    ------
    MockServer
        Server shared by this module and stopped when the module finishes.
    """
    with running_server(
        pinned_binary,
        tmp_path_factory.mktemp("vidai-scenarios"),
        ["--config-dir", str(FIXTURE_CONFIG), "--seen"],
    ) as running:
        yield running


def _event_blocks(response: StreamedResponse) -> list[str]:
    """Return only blank-line-terminated event blocks, discarding an EOF tail."""
    return [block for block in response.text.split("\n\n")[:-1] if block.startswith("event:")]


def _script_without_directives(case: str) -> str:
    """Return a scenario file as it should appear on the wire."""
    lines = (SCENARIO_DIR / f"{case}.sse").read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(line for line in lines if not line.startswith(DIRECTIVE_PREFIX))


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #


def _successful_posts(server: MockServer) -> int:
    """Read the demo route's completed 200 count independently of request recording."""
    metrics = server.request("GET", "/metrics")
    assert metrics.status == 200, f"expected metrics status 200, got {metrics.status}"
    for line in metrics.text.splitlines():
        if line.startswith("http_requests_total{"):
            labels = dict(re.findall(r'(\w+)="([^"]*)"', line))
            if labels == {"method": "POST", "path": "/demo/v1/messages", "status": "200"}:
                return int(line.rsplit(maxsplit=1)[-1])
    return 0


@when(parsers.parse('I stream a POST to "{path}" with the JSON body {count:d} times'))
def _stream_repeatedly(
    server: MockServer, context: dict[str, typ.Any], path: str, count: int, docstring: str
) -> None:
    """Repeat one streaming request, recording each reply or its absence.

    A connection dropped before any response byte is recorded as ``None``,
    which is how a cut that discarded everything looks to a client.
    """
    context["response"] = None
    context["stream"] = None
    context["successes_before"] = _successful_posts(server)
    cleared = server.request("GET", "/seen?clear=1")
    assert cleared.status == 200, f"expected to clear recording, got {cleared.status}"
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
        context["stream"] = attempts[-1]
    context["attempts"] = attempts


# --------------------------------------------------------------------------- #
# Then
# --------------------------------------------------------------------------- #


@then(parsers.parse("the stream delivered {count:d} events"))
def _delivered_events(context: dict[str, typ.Any], count: int) -> None:
    """The body holds exactly ``count`` whole events."""
    actual = len(_event_blocks(streamed(context)))
    assert actual == count, f"expected {count} complete events, got {actual}"


@then(
    parsers.parse("the second event arrived between {low:g} and {high:g} seconds after request start")
)
def _spacing(context: dict[str, typ.Any], low: float, high: float) -> None:
    """The second chunk cannot be consumed before the scripted delay elapses.

    Measuring from request start tolerates a reader that resumes after both
    chunks have arrived. The upper bound only catches a hang.
    """
    response = streamed(context)
    chunks = response.chunks
    assert len(chunks) >= 2, f"expected two chunks, got {len(chunks)}"
    elapsed = chunks[1].at - response.started
    assert low <= elapsed <= high, f"second event took {elapsed:.3f}s, expected {low}-{high}s"


def test_delay_accepts_events_buffered_while_the_reader_was_descheduled() -> None:
    """Coalesced read timestamps preserve the request-to-second-event delay."""
    response = StreamedResponse(
        status=200,
        headers={},
        started=10.0,
        chunks=[Chunk(b"event: a\n\n", 10.6), Chunk(b"event: b\n\n", 10.6)],
    )

    _spacing({"stream": response}, 0.3, 10.0)


def test_delay_rejects_a_second_event_before_the_lower_bound() -> None:
    """A peer that omits its delay still fails the lower-bound assertion."""
    response = StreamedResponse(
        status=200,
        headers={},
        started=10.0,
        chunks=[Chunk(b"event: a\n\n", 10.0), Chunk(b"event: b\n\n", 10.1)],
    )

    with pytest.raises(AssertionError, match="second event took"):
        _spacing({"stream": response}, 0.3, 10.0)


@then("the stream ended without its terminating chunk")
def _stream_dropped(context: dict[str, typ.Any]) -> None:
    """The connection was dropped, not closed with a zero-length chunk."""
    assert not streamed(context).complete, "cut stream unexpectedly included a terminator"


@then("the event line and the data line of the content_block_delta event are separate HTTP chunks")
def _split_chunks(context: dict[str, typ.Any]) -> None:
    """The directive turned one event into two HTTP chunks."""
    chunks = [chunk.data for chunk in streamed(context).chunks]
    event_index = chunks.index(b"event: content_block_delta\n")
    assert chunks[event_index + 1].startswith(b'data: {"type":"content_block_delta"}'), (
        f"expected content_block_delta in the next chunk, got {chunks[event_index + 1]!r}"
    )


@then("every HTTP chunk ends at a line boundary")
def _chunks_end_on_lines(context: dict[str, typ.Any]) -> None:
    """No chunk stops part-way through a line."""
    for chunk in streamed(context).chunks:
        assert chunk.data.endswith(b"\n"), f"chunk ends inside a line: {chunk.data!r}"


@then("the body is exactly the scenario file with its directives removed")
def _body_matches_script(context: dict[str, typ.Any]) -> None:
    """Whole lines, in order, are what reached the wire."""
    actual = streamed(context).text
    expected = _script_without_directives("split")
    assert actual == expected, f"expected split stream {expected!r}, got {actual!r}"


@then(parsers.parse('the body contains the line "{line}"'))
def _contains_line(context: dict[str, typ.Any], line: str) -> None:
    """A comment line was sent as written."""
    lines = streamed(context).text.splitlines()
    assert line in lines, f"expected stream line {line!r}, got {lines!r}"


@then("the body contains no vidai directive")
def _no_directives(context: dict[str, typ.Any]) -> None:
    """Directive lines are consumed by the server, never sent."""
    body = streamed(context).text
    assert body, "the stream carried no body to inspect"
    assert DIRECTIVE_PREFIX not in body, f"expected no playback directives, got {body!r}"


@then(parsers.parse('the stream header "{name}" is "{value}"'))
def _stream_header(context: dict[str, typ.Any], name: str, value: str) -> None:
    """The streamed reply carries the header with this exact value."""
    actual = streamed(context).headers.get(name.lower())
    assert actual == value, f"expected stream header {name} to equal {value!r}, got {actual!r}"


@then("the stream body is JSON")
def _stream_body_json(context: dict[str, typ.Any], docstring: str) -> None:
    """The whole reply body decodes to the expected document."""
    actual = json.loads(streamed(context).text)
    expected = json.loads(docstring)
    assert actual == expected, f"expected stream JSON {expected!r}, got {actual!r}"


@then("the server handled every explicit no-delay cut request")
def _recorded_cuts(server: MockServer, context: dict[str, typ.Any]) -> None:
    """Require both explicit selection and a generated 200 for every recorded POST."""
    reply = server.request("GET", "/seen")
    assert reply.status == 200, f"expected recording status 200, got {reply.status}"
    entries = reply.json()
    assert len(entries) == HAZARD_ATTEMPTS, (
        f"expected {HAZARD_ATTEMPTS} recorded requests, got {len(entries)}"
    )
    for entry in entries:
        assert entry["path"] == "/demo/v1/messages", f"unexpected route: {entry['path']!r}"
        scenario = entry["headers"].get("x-vidai-scenario")
        assert scenario == "cut-without-delay", f"unexpected explicit scenario: {scenario!r}"
        assert entry["message"]["stream"] is True, f"expected streaming: {entry['message']!r}"

    # Recording happens before handling. An unknown explicit scenario produces
    # a 500, whereas a played cut produces a 200 even if its head never arrives.
    handled = _successful_posts(server) - context["successes_before"]
    assert handled == HAZARD_ATTEMPTS, (
        f"expected {HAZARD_ATTEMPTS} successful scenario responses, got {handled}"
    )


def _cut_event() -> str:
    """Verify the scripted event and immediate cut even when every reply drops."""
    script = (SCENARIO_DIR / "cut-without-delay.sse").read_text(encoding="utf-8")
    event = 'event: message_start\ndata: {"type":"message_start"}\n\n'
    assert script.removesuffix("\n") == event + ":vidai-cut", (
        f"expected one message_start event followed by an immediate cut, got {script!r}"
    )
    return event


@then("at least one attempt lost the event before the cut")
def _hazard(context: dict[str, typ.Any]) -> None:
    """Without a delay the cut can discard the event written just before it.

    On 0.5.0 the connection can drop before the response head. An empty
    interrupted body also counts as loss. Every surviving event must match
    the script. The explicit scenario header disables provider fallback.
    """
    attempts: list[StreamedResponse | None] = context["attempts"]
    assert len(attempts) == HAZARD_ATTEMPTS, (
        f"expected {HAZARD_ATTEMPTS} stream attempts, got {len(attempts)}"
    )
    expected = _cut_event()
    lost = False
    for index, attempt in enumerate(attempts, start=1):
        if attempt is None:
            lost = True
            continue
        assert attempt.status == 200, f"attempt {index} expected 200, got {attempt.status}"
        assert not attempt.complete, f"attempt {index} finished normally despite the cut"
        if not attempt.body:
            lost = True
            continue
        assert attempt.text == expected, (
            f"attempt {index} expected {expected!r}, got {attempt.text!r}"
        )
    assert lost, f"the event survived the cut on all {HAZARD_ATTEMPTS} attempts"


@pytest.mark.parametrize("terminated", [False, True], ids=["truncated-tail", "two-complete"])
def test_event_count_requires_a_terminating_blank_line(*, terminated: bool) -> None:
    """Count complete events while discarding an unfinished event at EOF.

    Parameters
    ----------
    terminated : bool
        Whether the second event includes its terminating blank line.
    """
    body = b"event: a\ndata: 1\n\nevent: b\ndata: 2\n"
    if terminated:
        body += b"\n"
    response = StreamedResponse(status=200, headers={}, chunks=[Chunk(body, 0.0)])

    assert len(_event_blocks(response)) == (2 if terminated else 1), (
        "an event without its terminating blank line must not count as delivered"
    )
