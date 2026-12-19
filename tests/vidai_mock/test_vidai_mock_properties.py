"""Exercise chunk framing across payloads, wire fragmentation and termination."""

from __future__ import annotations

import socket
import typing as typ

from hypothesis import given, strategies as st

from vidai_support import StreamedResponse, _Reader, _read_chunks


class _FragmentedSocket:
    """Supply predetermined wire fragments through the socket reader interface."""

    def __init__(self, fragments: list[bytes]) -> None:
        """Retain the fragments in their original wire order."""
        self._fragments = iter(fragments)

    def recv(self, count: int) -> bytes:
        """Return the next bounded fragment, or EOF after the wire ends."""
        return next(self._fragments, b"")[:count]


@given(
    chunks=st.lists(st.binary(min_size=1, max_size=32), max_size=8),
    widths=st.lists(st.integers(min_value=1, max_value=19), min_size=1, max_size=12),
    extension=st.booleans(),
    uppercase=st.booleans(),
    padding=st.integers(min_value=0, max_value=3),
    ending=st.sampled_from([b"0\r\n\r\n", b"", b"0\r\n"]),
)
def test_chunk_reader_preserves_payload_and_requires_a_complete_terminator(
    chunks: list[bytes],
    widths: list[int],
    *,
    extension: bool,
    uppercase: bool,
    padding: int,
    ending: bytes,
) -> None:
    """Payload and completion survive varied framing and arbitrary read boundaries.

    Parameters
    ----------
    chunks : list[bytes]
        Non-empty HTTP chunk payloads, independent of socket read boundaries.
    widths : list[int]
        Fragment widths cycled across the encoded wire.
    extension : bool
        Whether each size line carries a chunk extension.
    uppercase : bool
        Whether hexadecimal size digits use capitals.
    padding : int
        Number of leading zeros added to each nonzero size.
    ending : bytes
        A complete terminator, EOF, or an incomplete terminator.
    """
    wire = b""
    for chunk in chunks:
        size = format(len(chunk), "X" if uppercase else "x")
        suffix = b";fixture=value" if extension else b""
        wire += ("0" * padding + size).encode() + suffix + b"\r\n" + chunk + b"\r\n"
    wire += ending
    fragments = []
    offset = 0
    while offset < len(wire):
        width = widths[len(fragments) % len(widths)]
        fragments.append(wire[offset : offset + width])
        offset += width
    reader = _Reader(typ.cast("socket.socket", _FragmentedSocket(fragments)))
    response = StreamedResponse(status=200, headers={})

    _read_chunks(reader, response)

    assert response.body == b"".join(chunks), "chunk framing changed the payload"
    assert [chunk.data for chunk in response.chunks] == chunks, "chunk boundaries changed"
    assert response.complete == (ending == b"0\r\n\r\n"), "EOF was mistaken for termination"
