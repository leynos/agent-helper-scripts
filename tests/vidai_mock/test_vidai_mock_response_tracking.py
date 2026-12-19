"""Controls for switching between buffered and streamed request steps."""

from __future__ import annotations

from collections.abc import Callable
import typing as typ
from unittest.mock import Mock

import pytest

import conftest as steps
from vidai_support import MockServer, Response, StreamedResponse


@pytest.mark.parametrize(
    ("step", "arguments"),
    [
        (steps._get, ("/x",)),
        (steps._post_json, ("/x", "{}")),
        (steps._post_empty, ("/x",)),
        (steps._post_sized, ("/x", 2)),
    ],
    ids=["get", "post-json", "post-empty", "post-sized"],
)
def test_status_follows_each_request_when_switching_response_modes(
    step: Callable[..., None], arguments: tuple[object, ...]
) -> None:
    """Both request directions replace stale slots and reject the old status."""
    server = Mock(spec=MockServer)
    server.request.return_value = Response(status=200, headers={}, body=b"{}")
    server.stream.return_value = StreamedResponse(status=404, headers={})
    context: dict[str, typ.Any] = {"headers": {}, "response": None, "stream": None}

    step(server, context, *arguments)
    steps._status_is(context, 200)
    steps._stream_json(server, context, "/missing", "{}")
    steps._status_is(context, 404)
    with pytest.raises(AssertionError, match="expected 200, got 404"):
        steps._status_is(context, 200)

    step(server, context, *arguments)
    steps._status_is(context, 200)
    with pytest.raises(AssertionError, match="expected 404, got 200"):
        steps._status_is(context, 404)
    assert context["stream"] is None, "a buffered request must clear the old stream"
