"""Negative controls for the ``vidai-mock`` suite's own harness.

A harness that accepted everything would leave every scenario passing for the
wrong reason, so these point it at a wrong expectation, or at a peer that
misbehaves in a known way, and assert that the mistake is caught:

* the JSON-field comparison rejects a wrong model against the real server;
* the chunk reader reports a stream dropped without its terminating chunk as
  incomplete, and a properly closed one as complete;
* the chunk reader preserves HTTP chunk boundaries and measures elapsed time
  from request start, including a pause scripted by the peer.

The misbehaving peer is a tiny loopback socket server that speaks just enough
HTTP to script chunk boundaries and pauses exactly. Additional controls
cover the no-delay cut, environment isolation and child process shutdown.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
import contextlib
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import typing as typ
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import pytest

import test_vidai_mock_scenarios as playback
import vidai_support

from vidai_support import (
    LOOPBACK,
    MockServer,
    assert_json_field,
    running_server,
)

HEAD = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
TERMINATOR = b"0\r\n\r\n"
PAUSE_SECONDS = 0.25


def _chunk(data: bytes) -> bytes:
    """Return ``data`` framed as one HTTP chunk."""
    return f"{len(data):X}\r\n".encode() + data + b"\r\n"


@contextlib.contextmanager
def scripted_peer(script: Sequence[bytes | float]) -> Iterator[MockServer]:
    """Serve one connection by sending ``script``, then closing it.

    Parameters
    ----------
    script : Sequence[bytes | float]
        Byte strings to send individually and pauses in seconds.

    Yields
    ------
    MockServer
        Client for the local peer, available until the context exits.
    """
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((LOOPBACK, 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    def serve() -> None:
        """Accept one client, read its request, and play the script."""
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(5)
            connection.recv(65536)
            for step in script:
                if isinstance(step, float):
                    time.sleep(step)
                else:
                    connection.sendall(step)
                    time.sleep(0.02)
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield _Peer(port)
    finally:
        listener.close()
        thread.join(timeout=5)


class _Peer(MockServer):
    """A ``MockServer`` view of a scripted peer, which has no process to stop."""

    def __init__(self, port: int) -> None:
        """Record only the port; there is no process or stderr file."""
        self.port = port


@pytest.fixture(scope="module")
def server(pinned_binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[MockServer]:
    """Run one default binary for the live control.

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
    with running_server(pinned_binary, tmp_path_factory.mktemp("vidai-controls")) as running:
        yield running


def test_a_wrong_model_expectation_is_caught_against_the_real_server(
    server: MockServer,
) -> None:
    """The comparison passes the true model and rejects any other."""
    reply = server.request(
        "POST",
        "/v1/chat/completions",
        body={"model": "gpt-x-1", "messages": [{"role": "user", "content": "Hi"}]},
    )

    assert_json_field(reply.json(), "model", "gpt-x-1")
    with pytest.raises(AssertionError, match="expected 'gpt-x-2', got 'gpt-x-1'"):
        assert_json_field(reply.json(), "model", "gpt-x-2")


def test_a_stream_dropped_without_a_terminating_chunk_is_incomplete() -> None:
    """Dropping the connection after an event is not a finished body."""
    with scripted_peer([HEAD, _chunk(b"event: a\n\n")]) as peer:
        dropped = peer.stream("POST", "/x", body=b"{}")

    assert dropped.body == b"event: a\n\n", "drop lost the first event"
    assert not dropped.complete, "dropped stream reported a terminator"


def test_a_stream_closed_with_a_terminating_chunk_is_complete() -> None:
    """The same body, properly terminated, is reported as complete."""
    with scripted_peer([HEAD, _chunk(b"event: a\n\n"), TERMINATOR]) as peer:
        finished = peer.stream("POST", "/x", body=b"{}")

    assert finished.body == b"event: a\n\n", "closed stream lost the first event"
    assert finished.complete, "closed stream missing its terminator"


def test_separate_writes_stay_separate_chunks_and_one_write_stays_one() -> None:
    """Chunk boundaries are the wire's, not an artefact of how reads coalesce."""
    with scripted_peer([HEAD, _chunk(b"event: a\n"), _chunk(b"data: 1\n\n"), TERMINATOR]) as peer:
        split = peer.stream("POST", "/x", body=b"{}")
    with scripted_peer([HEAD, _chunk(b"event: a\ndata: 1\n\n"), TERMINATOR]) as peer:
        whole = peer.stream("POST", "/x", body=b"{}")

    assert [chunk.data for chunk in split.chunks] == [b"event: a\n", b"data: 1\n\n"], (
        "expected two distinct event and data chunks"
    )
    assert [chunk.data for chunk in whole.chunks] == [b"event: a\ndata: 1\n\n"], (
        "expected a single combined chunk"
    )
    assert split.body == whole.body, "chunk boundaries changed the event body"


def test_second_chunk_consumption_includes_the_peer_delay() -> None:
    """A paused peer delays second-chunk consumption even if reads coalesce."""
    with scripted_peer(
        [HEAD, _chunk(b"event: a\n\n"), PAUSE_SECONDS, _chunk(b"event: b\n\n"), TERMINATOR]
    ) as peer:
        paced = peer.stream("POST", "/x", body=b"{}")

    elapsed = paced.chunks[1].at - paced.started
    assert elapsed >= PAUSE_SECONDS * 0.8, f"elapsed {elapsed:.3f}s lost the peer's pause"


def test_chunk_timestamps_precede_reading_the_rest_of_the_body() -> None:
    """Advancing the peer clock rejects timestamps assigned only at body end."""
    clock = [0.0]

    class TimedSocket:
        """Deliver a second wire fragment at a later simulated time."""

        def __init__(self) -> None:
            """Keep the first and delayed second chunks separately available."""
            self.fragments = iter(
                [_chunk(b"event: a\n\n"), _chunk(b"event: b\n\n") + TERMINATOR]
            )

        def recv(self, _size: int) -> bytes:
            """Advance time only after the first fragment was consumed."""
            fragment = next(self.fragments, b"")
            if fragment.startswith(_chunk(b"event: b\n\n")):
                clock[0] = PAUSE_SECONDS
            return fragment

    peer = typ.cast("socket.socket", TimedSocket())
    response = vidai_support.StreamedResponse(status=200, headers={})
    with patch.object(vidai_support, "time", SimpleNamespace(monotonic=lambda: clock[0])):
        vidai_support._read_chunks(vidai_support._Reader(peer), response)

    assert [chunk.at for chunk in response.chunks] == [0.0, PAUSE_SECONDS], (
        "each chunk must be timestamped before reading the next wire fragment"
    )


@pytest.mark.parametrize(
    ("status", "body", "complete", "diagnostic"),
    [
        (404, b'{"error":"missing"}', False, "expected 200, got 404"),
        (200, b'{"error":"missing"}', False, "expected 'event: message_start"),
        (200, b"", True, "finished normally"),
    ],
)
def test_cut_rejects_an_unplayed_scenario(
    status: int, body: bytes, complete: bool, diagnostic: str
) -> None:
    """An earlier dropped response cannot hide a later unrelated reply.

    Parameters
    ----------
    status : int
        HTTP status of the final attempt.
    body : bytes
        Response body for an unplayed scenario.
    complete : bool
        Whether a normal terminator arrived.
    diagnostic : str
        Expected reason for rejecting the reply.
    """
    reply = vidai_support.StreamedResponse(
        status=status, headers={}, chunks=[vidai_support.Chunk(body, 0.0)], complete=complete
    )
    attempts = [None] * (playback.HAZARD_ATTEMPTS - 1) + [reply]
    with pytest.raises(AssertionError, match=diagnostic):
        playback._hazard({"attempts": attempts})


def test_cut_requires_loss_even_when_every_event_matches() -> None:
    """Require a lost event and allow a 200 response cut before any body bytes."""
    body = playback._script_without_directives("cut-without-delay").encode()
    delivered = vidai_support.StreamedResponse(
        status=200, headers={}, chunks=[vidai_support.Chunk(body, 0.0)]
    )
    attempts = [delivered] * playback.HAZARD_ATTEMPTS
    with pytest.raises(AssertionError, match="survived the cut"):
        playback._hazard({"attempts": attempts})
    attempts[-1] = vidai_support.StreamedResponse(status=200, headers={})
    playback._hazard({"attempts": attempts})


def test_server_environment_removes_only_configuration_overrides() -> None:
    """Keep unrelated variables when isolating the mock server from the host."""
    variables = {"VIDAIMOCK_HOST": "example.invalid", "RUST_LOG": "trace", "KEEP": "yes"}
    with patch.dict(os.environ, variables, clear=True):
        cleaned = vidai_support.clean_environment()
    assert cleaned == {"KEEP": "yes"}, f"expected only the unrelated variable, got {cleaned!r}"


@pytest.mark.parametrize("timeout", [False, True])
def test_stop_escalates_only_after_a_timeout(tmp_path: Path, *, timeout: bool) -> None:
    """Wait for termination and reap the child after a forced stop.

    Parameters
    ----------
    tmp_path : Path
        Directory for the server wrapper's diagnostic path.
    timeout : bool
        Whether the first wait exceeds its deadline.
    """
    process = Mock(spec=subprocess.Popen)
    process.poll.return_value = None
    limit = vidai_support.STOP_TIMEOUT_SECONDS
    if timeout:
        process.wait.side_effect = [subprocess.TimeoutExpired("vidaimock", limit), 0]
    MockServer(process, 1234, tmp_path / "stderr.log").stop()
    expected = [call.poll(), call.terminate(), call.wait(timeout=limit)]
    if timeout:
        expected.extend([call.kill(), call.wait()])
    assert process.mock_calls == expected, f"unexpected shutdown sequence: {process.mock_calls}"


@pytest.mark.parametrize("script", [":vidai-cut\n", 'event: message_start\ndata: {"type":"message_start"}\n\n'])
def test_all_dropped_attempts_still_require_the_scripted_cut(tmp_path: Path, script: str) -> None:
    """Missing event or cut invalidates a run even when every request drops.

    Parameters
    ----------
    tmp_path : Path
        Isolated scenario directory.
    script : str
        Fixture missing either the event or the cut directive.
    """
    (tmp_path / "cut-without-delay.sse").write_text(script, encoding="utf-8")
    with (
        patch.object(playback, "SCENARIO_DIR", tmp_path),
        pytest.raises(AssertionError, match="expected one message_start event"),
    ):
        playback._hazard({"attempts": [None] * playback.HAZARD_ATTEMPTS})


def test_recording_alone_cannot_prove_cut_playback() -> None:
    """Reject recorded requests whose handler never produced a successful reply."""
    server = Mock(spec=MockServer)
    entry = {
        "path": "/demo/v1/messages",
        "headers": {"x-vidai-scenario": "cut-without-delay"},
        "message": {"stream": True},
    }
    recorded = Mock(status=200)
    recorded.json.return_value = [entry] * playback.HAZARD_ATTEMPTS
    counter = 'http_requests_total{status="200",path="/demo/v1/messages",method="POST"}'
    before = 7
    unchanged = Mock(status=200, text=f"{counter} {before}")
    advanced = Mock(status=200, text=f"{counter} {before + playback.HAZARD_ATTEMPTS}")
    server.request.side_effect = [recorded, unchanged, recorded, advanced]
    with pytest.raises(AssertionError, match="successful scenario responses, got 0"):
        playback._recorded_cuts(server, {"successes_before": before})
    playback._recorded_cuts(server, {"successes_before": before})
