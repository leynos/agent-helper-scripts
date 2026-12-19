"""Run the pinned VidaiMock binary and talk to it over plain HTTP.

The behavioural suite for the ``vidai-mock`` skill drives a real server
process, so the harness owns three things the scenarios should not repeat:

* starting one binary on a free loopback port, waiting for ``GET /health`` and
  stopping only the process it started;
* ordinary request/response calls through ``http.client``; and
* an incremental reader for streamed responses that parses the chunked
  transfer framing itself, so a scenario can see each HTTP chunk, when it
  arrived, and whether the body ended with its terminating chunk. A buffering
  client such as ``http.client`` hides all three.

Nothing here kills by name or pattern: the host is shared with other agents,
so the only signals sent go to the ``Popen`` this module created.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
import contextlib
from dataclasses import dataclass, field
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import typing as typ

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent.parent
PIN_PATH = Path(__file__).resolve().parent / "pin.toml"
FIXTURE_CONFIG = REPOSITORY_ROOT / "tests" / "fixtures" / "vidai_mock" / "config"

LOOPBACK = "127.0.0.1"

#: How long a freshly started server may take to answer ``GET /health``.
READY_TIMEOUT_SECONDS = 30.0

#: How long one request may take before the harness gives up on it.
REQUEST_TIMEOUT_SECONDS = 20.0

#: How long a terminated server may take to exit before it is killed.
STOP_TIMEOUT_SECONDS = 10.0

_CRLF = b"\r\n"


def free_port() -> int:
    """Bind briefly to obtain a currently available loopback port.

    Returns
    -------
    int
        Port number released when the probe socket closes.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def clean_environment() -> dict[str, str]:
    """Return the environment the server starts with.

    ``VIDAIMOCK_*`` variables configure the binary and outrank
    ``mock-server.toml``, so an inherited one could change what the suite
    observes; ``RUST_LOG`` only changes verbosity but is dropped for the same
    reason.

    Returns
    -------
    dict[str, str]
        Environment variables passed to the server process.
    """
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("VIDAIMOCK_") and key != "RUST_LOG"
    }


@dataclass(frozen=True)
class Response:
    """One buffered HTTP response.

    Attributes
    ----------
    status
        HTTP status code.
    headers
        Response headers keyed by lowercase name.
    body
        Complete response body bytes.
    """

    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> typ.Any:  # noqa: ANN401 - decoded JSON is untyped.
        """Decode the response body as JSON.

        Returns
        -------
        Any
            Value decoded from the response body.
        """
        return json.loads(self.body)

    @property
    def text(self) -> str:
        """Decode the response body as UTF-8 text.

        Returns
        -------
        str
            Decoded response body.
        """
        return self.body.decode("utf-8")


@dataclass(frozen=True)
class Chunk:
    """One HTTP chunk of a streamed body and when it was read.

    Attributes
    ----------
    data
        Chunk payload bytes.
    at
        Monotonic timestamp recorded when the client read the chunk.
    """

    data: bytes
    at: float


@dataclass
class StreamedResponse:
    """A response read incrementally from chunked transfer framing.

    Attributes
    ----------
    status
        HTTP status code.
    headers
        Response headers keyed by lowercase name.
    chunks
        Body chunks in the order read by the client.
    complete
        Whether the terminating zero-length chunk was read.
    started
        Monotonic timestamp recorded before sending the request.
    """

    status: int
    headers: dict[str, str]
    chunks: list[Chunk] = field(default_factory=list)
    complete: bool = False
    started: float = 0.0

    @property
    def body(self) -> bytes:
        """Join chunk payloads in read order.

        Returns
        -------
        bytes
            Body bytes accumulated so far.
        """
        return b"".join(chunk.data for chunk in self.chunks)

    @property
    def text(self) -> str:
        """Decode the joined body as UTF-8 text.

        Returns
        -------
        str
            Decoded body.
        """
        return self.body.decode("utf-8")

    @property
    def lines(self) -> list[str]:
        """Return the non-empty lines of the joined body.

        Returns
        -------
        list[str]
            Non-empty decoded body lines.
        """
        return [line for line in self.text.splitlines() if line.strip()]


class _Reader:
    """Buffer a socket so lines and exact byte counts can be read from it."""

    def __init__(self, connection: socket.socket) -> None:
        """Wrap ``connection`` with an empty buffer."""
        self._connection = connection
        self._buffer = b""

    def _fill(self) -> None:
        """Read more bytes, or raise ``EOFError`` when the peer is done."""
        try:
            received = self._connection.recv(65536)
        except (ConnectionResetError, BrokenPipeError) as error:
            raise EOFError("connection reset") from error
        if not received:
            raise EOFError("connection closed")
        self._buffer += received

    def line(self) -> bytes:
        """Return the next CRLF-terminated line without its terminator."""
        while _CRLF not in self._buffer:
            self._fill()
        line, self._buffer = self._buffer.split(_CRLF, 1)
        return line

    def exact(self, count: int) -> bytes:
        """Return exactly ``count`` bytes."""
        while len(self._buffer) < count:
            self._fill()
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def rest(self) -> bytes:
        """Return everything until the peer closes the connection."""
        with contextlib.suppress(EOFError):
            while True:
                self._fill()
        data, self._buffer = self._buffer, b""
        return data


def _read_head(reader: _Reader) -> tuple[int, dict[str, str]]:
    """Read the status line and headers of a response."""
    status = int(reader.line().split(b" ", 2)[1])
    headers: dict[str, str] = {}
    while line := reader.line():
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
    return status, headers


def _read_chunks(reader: _Reader, response: StreamedResponse) -> None:
    """Append each chunk to ``response`` and note whether the body terminated.

    The body is complete only after the zero-length chunk, any trailer fields,
    and their final empty line arrive. Invalid payload delimiters raise
    ``ValueError``.
    A peer that closes or resets the connection before it leaves
    ``response.complete`` false, which is how a dropped stream is told apart
    from a finished one.
    """
    try:
        while True:
            size = int(reader.line().split(b";", 1)[0], 16)
            if size == 0:
                while reader.line():
                    pass
                response.complete = True
                return
            data = reader.exact(size)
            if reader.exact(len(_CRLF)) != _CRLF:
                raise ValueError("HTTP chunk payload is not followed by CRLF")
            response.chunks.append(Chunk(data=data, at=time.monotonic()))
    except EOFError:
        return


def build_request(
    method: str, path: str, body: bytes | None, headers: dict[str, str], host: str
) -> bytes:
    """Build an HTTP/1.1 request that closes the connection.

    Parameters
    ----------
    method
        HTTP method to send.
    path
        Request target, including its leading slash.
    body
        Optional request body bytes.
    headers
        Additional request headers.
    host
        Host header value.

    Returns
    -------
    bytes
        Encoded request head followed by the body bytes.
    """
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
    lines.extend(f"{name}: {value}" for name, value in headers.items())
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
    return head + (body or b"")


class MockServer:
    """One running VidaiMock process and the address it listens on.

    Attributes
    ----------
    process
        Child process owned by this server wrapper.
    port
        Loopback port used by the process.
    stderr
        File receiving the process's standard error.
    """

    def __init__(self, process: subprocess.Popen[bytes], port: int, stderr: Path) -> None:
        """Initialize the wrapper for a started server.

        Parameters
        ----------
        process
            Started VidaiMock child process.
        port
            Loopback port used by the process.
        stderr
            File receiving the process's standard error.
        """
        self.process = process
        self.port = port
        self.stderr = stderr

    @property
    def host(self) -> str:
        """Return the loopback address of the server.

        Returns
        -------
        str
            Host and port in ``host:port`` form.
        """
        return f"{LOOPBACK}:{self.port}"

    def stderr_text(self) -> str:
        """Read the server's standard error output so far.

        Returns
        -------
        str
            Text written to the stderr file.
        """
        return self.stderr.read_text(encoding="utf-8", errors="replace")

    def request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | dict[str, typ.Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Send one request and return the fully buffered response.

        A ``dict`` body is sent as JSON with the matching content type.

        Parameters
        ----------
        method
            HTTP method to send.
        path
            Request target, including its leading slash.
        body
            Optional bytes or JSON object to send.
        headers
            Additional request headers.

        Returns
        -------
        Response
            Complete buffered response.
        """
        sent = dict(headers or {})
        payload: bytes | None
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            sent.setdefault("Content-Type", "application/json")
        else:
            payload = body
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=REQUEST_TIMEOUT_SECONDS)
        try:
            connection.request(method, path, body=payload, headers=sent)
            reply = connection.getresponse()
            return Response(
                status=reply.status,
                headers={name.lower(): value for name, value in reply.getheaders()},
                body=reply.read(),
            )
        finally:
            connection.close()

    def stream(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, typ.Any] | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> StreamedResponse:
        """Send one request and read the chunked response incrementally.

        Each chunk is stamped when it is read. A response without chunked
        framing, such as a scenario ``.status`` reply, is returned as a single
        chunk holding the whole body and ``complete`` true.

        Parameters
        ----------
        method
            HTTP method to send.
        path
            Request target, including its leading slash.
        body
            Optional bytes or JSON object to send.
        headers
            Additional request headers.

        Returns
        -------
        StreamedResponse
            Response with client read timestamps for its chunks.
        """
        sent = dict(headers or {})
        payload: bytes | None
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            sent.setdefault("Content-Type", "application/json")
        else:
            payload = body
        started = time.monotonic()
        with socket.create_connection((LOOPBACK, self.port), timeout=REQUEST_TIMEOUT_SECONDS) as sock:
            sock.sendall(build_request(method, path, payload, sent, self.host))
            reader = _Reader(sock)
            status, reply_headers = _read_head(reader)
            response = StreamedResponse(status=status, headers=reply_headers, started=started)
            if reply_headers.get("transfer-encoding", "").lower() == "chunked":
                _read_chunks(reader, response)
                return response
            length = reply_headers.get("content-length")
            data = reader.exact(int(length)) if length is not None else reader.rest()
            response.chunks.append(Chunk(data=data, at=time.monotonic()))
            response.complete = True
            return response

    def stop(self) -> None:
        """Stop the owned process, escalating if it exceeds the wait limit.

        Returns
        -------
        None
            Returns after the process exits.
        """
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def _wait_until_ready(server: MockServer) -> None:
    """Poll ``GET /health`` until it answers, or fail with the server's stderr."""
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.process.poll() is not None:
            break
        with contextlib.suppress(OSError, http.client.HTTPException):
            if server.request("GET", "/health").status == 200:
                return
        time.sleep(0.05)
    server.stop()
    raise RuntimeError(
        f"VidaiMock did not become ready on {server.host}; stderr:\n{server.stderr_text()}"
    )


@contextlib.contextmanager
def running_server(
    binary: Path, workdir: Path, arguments: Sequence[str] = ()
) -> Iterator[MockServer]:
    """Start the binary on a free loopback port and stop it afterwards.

    Parameters
    ----------
    binary
        The verified VidaiMock executable.
    workdir
        A scratch directory that receives ``stderr.log`` and serves as the
        working directory, so the server never reads a stray ``mock-server.toml``.
    arguments
        Extra command-line flags, such as ``--seen`` or ``--config-dir DIR``.

    Yields
    ------
    MockServer
        Ready server wrapper, stopped when the context exits.

    Raises
    ------
    RuntimeError
        Raised, carrying the server's stderr, when it never answers
        ``GET /health``.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    stderr_path = workdir / "stderr.log"
    port = free_port()
    command = [str(binary), "--host", LOOPBACK, "-p", str(port), *arguments]
    with stderr_path.open("wb") as stderr:
        process = subprocess.Popen(  # noqa: S603 - the binary is digest-verified.
            command,
            cwd=workdir,
            env=clean_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
        )
    server = MockServer(process, port, stderr_path)
    try:
        _wait_until_ready(server)
        yield server
    finally:
        server.stop()


def dig(
    document: typ.Any, path: str
) -> typ.Any:  # noqa: ANN401 - decoded JSON values have no fixed schema.
    """Return the value at a dotted path, using digits as list indices.

    Parameters
    ----------
    document
        Arbitrary decoded JSON value to traverse.
    path
        Dot-separated object keys and list indices.

    Returns
    -------
    Any
        Value found at the requested path.
    """
    current = document
    for part in path.split("."):
        current = current[int(part)] if isinstance(current, list) else current[part]
    return current


def buffered(context: dict[str, typ.Any]) -> Response:
    """Return the buffered response produced by a scenario step.

    Parameters
    ----------
    context
        Scenario context containing the buffered response slot.

    Returns
    -------
    Response
        Buffered HTTP response from the scenario.
    """
    response = context["response"]
    assert response is not None, "the scenario sent no buffered request"
    return typ.cast("Response", response)


def streamed(context: dict[str, typ.Any]) -> StreamedResponse:
    """Return the streamed response produced by a scenario step.

    Parameters
    ----------
    context
        Scenario context containing the streamed response slot.

    Returns
    -------
    StreamedResponse
        Incrementally read HTTP response from the scenario.
    """
    response = context["stream"]
    assert response is not None, "the scenario sent no streaming request"
    return typ.cast("StreamedResponse", response)


def assert_json_field(
    document: typ.Any, path: str, expected: typ.Any
) -> None:  # noqa: ANN401 - decoded JSON values have no fixed schema.
    """Assert that the value at a dotted ``path`` equals ``expected``.

    The scenario steps and the negative controls share this check, so the
    controls prove the very comparison the scenarios rely on.

    Parameters
    ----------
    document
        Arbitrary decoded JSON value to inspect.
    path
        Dot-separated object keys and list indices.
    expected
        Expected decoded JSON value at ``path``.

    Raises
    ------
    AssertionError
        If the selected value differs from ``expected``.
    """
    actual = dig(document, path)
    assert actual == expected, f"{path}: expected {expected!r}, got {actual!r}"
