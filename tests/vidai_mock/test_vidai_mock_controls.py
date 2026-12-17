"""Negative controls for the ``vidai-mock`` suite's own harness.

A harness that accepted everything would leave every scenario passing for the
wrong reason, so these point it at a wrong expectation, or at a peer that
misbehaves in a known way, and assert that the mistake is caught:

* the JSON-field comparison rejects a wrong model against the real server;
* the chunk reader reports a stream dropped without its terminating chunk as
  incomplete, and a properly closed one as complete;
* the chunk reader keeps two writes as two HTTP chunks and stamps each when it
  is read, so a buffering reader would be distinguishable from it.

The misbehaving peer is a tiny loopback socket server that speaks just enough
HTTP to script chunk boundaries and pauses exactly.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
import contextlib
from pathlib import Path
import socket
import threading
import time

import pytest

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

    Each ``bytes`` item is sent with its own ``sendall``; each ``float`` is a
    pause in seconds. Returns a stand-in server that talks to the peer.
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
    """Run one default binary for the live control."""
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

    assert dropped.body == b"event: a\n\n"
    assert not dropped.complete


def test_a_stream_closed_with_a_terminating_chunk_is_complete() -> None:
    """The same body, properly terminated, is reported as complete."""
    with scripted_peer([HEAD, _chunk(b"event: a\n\n"), TERMINATOR]) as peer:
        finished = peer.stream("POST", "/x", body=b"{}")

    assert finished.body == b"event: a\n\n"
    assert finished.complete


def test_separate_writes_stay_separate_chunks_and_one_write_stays_one() -> None:
    """Chunk boundaries are the wire's, not an artefact of how reads coalesce."""
    with scripted_peer([HEAD, _chunk(b"event: a\n"), _chunk(b"data: 1\n\n"), TERMINATOR]) as peer:
        split = peer.stream("POST", "/x", body=b"{}")
    with scripted_peer([HEAD, _chunk(b"event: a\ndata: 1\n\n"), TERMINATOR]) as peer:
        whole = peer.stream("POST", "/x", body=b"{}")

    assert [chunk.data for chunk in split.chunks] == [b"event: a\n", b"data: 1\n\n"]
    assert [chunk.data for chunk in whole.chunks] == [b"event: a\ndata: 1\n\n"]
    assert split.body == whole.body


def test_chunks_are_stamped_when_they_arrive_not_when_the_body_ends() -> None:
    """A paused peer shows up as a gap between chunks, as ``curl -N`` would see."""
    with scripted_peer(
        [HEAD, _chunk(b"event: a\n\n"), PAUSE_SECONDS, _chunk(b"event: b\n\n"), TERMINATOR]
    ) as peer:
        paced = peer.stream("POST", "/x", body=b"{}")

    gap = paced.chunks[1].at - paced.chunks[0].at
    assert gap >= PAUSE_SECONDS * 0.8, f"gap {gap:.3f}s lost the peer's pause"
