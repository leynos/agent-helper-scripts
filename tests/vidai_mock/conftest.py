"""Shared fixtures and steps for the ``vidai-mock`` skill's behavioural suite.

Every module here drives the real, digest-pinned VidaiMock binary. The
session-wide ``pinned_binary`` fixture verifies it before anything runs and
*fails* (it never skips) when the binary is missing or is not the pinned
bytes, naming ``make vidaimock``: a gate that skipped without its subject would
pass having validated nothing.

The steps defined here read as the skill's claims and are shared by the
feature modules. Each module supplies its own ``server`` fixture, because each
feature starts the binary with the flags its scenarios need.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import typing as typ

import pytest
from pytest_bdd import given, parsers, then, when

from vidai_support import (
    PIN_PATH,
    REPOSITORY_ROOT,
    MockServer,
    assert_json_field,
    buffered,
    dig,
    streamed,
)

SCRIPTS_PATH = REPOSITORY_ROOT / "scripts"
if str(SCRIPTS_PATH) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_PATH))

import vidaimock_pin  # noqa: E402 - needs the scripts directory on the path.


@pytest.fixture(scope="session")
def pin() -> vidaimock_pin.Pin:
    """Read the release selected for the behavioural suite.

    Returns
    -------
    vidaimock_pin.Pin
        The release metadata and both expected digests from the manifest.
    """
    return vidaimock_pin.load_pin(PIN_PATH)


@pytest.fixture(scope="session", autouse=True)
def pinned_binary(pin: vidaimock_pin.Pin) -> Path:
    """Return the verified binary, or fail the run naming ``make vidaimock``.

    The check hashes the installed binary and downloads nothing. It is
    autouse, so every test errors with the same repair instruction when the
    release is absent or altered; there is no path on which the suite quietly
    runs against some other binary or not at all.

    Parameters
    ----------
    pin : vidaimock_pin.Pin
        Release to locate and verify.

    Returns
    -------
    Path
        Executable matching the pin in the configured installation directory.
    """
    try:
        vidaimock_pin.require_platform()
        return vidaimock_pin.verify_binary(vidaimock_pin.default_home(), pin)
    except vidaimock_pin.VidaiMockError as error:
        pytest.fail(str(error), pytrace=False)


@pytest.fixture
def context() -> dict[str, typ.Any]:
    """Start each scenario with empty headers and no response.

    Returns
    -------
    dict[str, typing.Any]
        Scenario state with separate slots for buffered and streamed responses.
    """
    return {"headers": {}, "response": None, "stream": None}


# --------------------------------------------------------------------------- #
# Given
# --------------------------------------------------------------------------- #


@given(parsers.parse('the request header "{name}" is "{value}"'))
def _request_header(context: dict[str, typ.Any], name: str, value: str) -> None:
    """Add a header to the next request."""
    context["headers"][name] = value


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #


@when(parsers.parse('I GET "{path}"'))
def _get(server: MockServer, context: dict[str, typ.Any], path: str) -> None:
    """Send a GET request with no body."""
    context["stream"] = None
    context["response"] = server.request("GET", path, headers=context["headers"])


@when(parsers.parse('I POST "{path}" with the JSON body'))
def _post_json(
    server: MockServer, context: dict[str, typ.Any], path: str, docstring: str
) -> None:
    """Send a POST whose JSON body is the step's docstring."""
    context["stream"] = None
    context["response"] = server.request(
        "POST", path, body=json.loads(docstring), headers=context["headers"]
    )


@when(parsers.parse('I POST "{path}" with an empty body'))
def _post_empty(server: MockServer, context: dict[str, typ.Any], path: str) -> None:
    """Send a POST with a zero-length body."""
    context["stream"] = None
    context["response"] = server.request("POST", path, body=b"", headers=context["headers"])


@when(parsers.parse('I POST "{path}" with a body of {size:d} bytes'))
def _post_sized(
    server: MockServer, context: dict[str, typ.Any], path: str, size: int
) -> None:
    """Send a POST whose body is ``size`` bytes of padding."""
    headers = {"Content-Type": "application/json", **context["headers"]}
    context["stream"] = None
    context["response"] = server.request("POST", path, body=b" " * size, headers=headers)


@when(parsers.parse('I stream a POST to "{path}" with the JSON body'))
def _stream_json(
    server: MockServer, context: dict[str, typ.Any], path: str, docstring: str
) -> None:
    """Send a POST and read the reply incrementally from its chunk framing."""
    context["response"] = None
    context["stream"] = server.stream(
        "POST", path, body=json.loads(docstring), headers=context["headers"]
    )


# --------------------------------------------------------------------------- #
# Then: buffered responses
# --------------------------------------------------------------------------- #


@then(parsers.parse("the status is {status:d}"))
def _status_is(context: dict[str, typ.Any], status: int) -> None:
    """The reply, buffered or streamed, carries the status."""
    response = context["response"] or context["stream"]
    assert response is not None, "the scenario received no response"
    assert response.status == status, f"expected {status}, got {response.status}: {response.body!r}"


@then("the JSON body is exactly")
def _json_body_exactly(context: dict[str, typ.Any], docstring: str) -> None:
    """The decoded body equals the decoded docstring, key for key."""
    assert buffered(context).json() == json.loads(docstring), (
        "response body differs from the expected JSON"
    )


@then(parsers.parse('the JSON field "{path}" is {value}'))
def _json_field_is(context: dict[str, typ.Any], path: str, value: str) -> None:
    """The field at the dotted path equals a JSON literal such as ``"x"`` or ``120``."""
    assert_json_field(buffered(context).json(), path, json.loads(value))


@then(parsers.parse('the JSON field "{path}" starts with "{prefix}"'))
def _json_field_starts(context: dict[str, typ.Any], path: str, prefix: str) -> None:
    """The string at the dotted path begins with ``prefix``."""
    actual = dig(buffered(context).json(), path)
    assert isinstance(actual, str), f"expected a string at {path}"
    assert actual.startswith(prefix), f"{path}: {actual!r} does not start with {prefix!r}"


@then(parsers.parse('the JSON field "{path}" has {count:d} words'))
def _json_field_words(context: dict[str, typ.Any], path: str, count: int) -> None:
    """The string at the dotted path is made of exactly ``count`` words."""
    actual = dig(buffered(context).json(), path)
    assert isinstance(actual, str), f"expected a string at {path}"
    assert len(actual.split()) == count, f"{path}: {actual!r} is not {count} words"


@then(parsers.parse('the response header "{name}" is "{value}"'))
def _header_is(context: dict[str, typ.Any], name: str, value: str) -> None:
    """The buffered reply carries the header with exactly this value."""
    assert buffered(context).headers.get(name.lower()) == value, (
        f"expected header {name} to equal {value!r}"
    )


@then(parsers.parse('the response carries a "{name}" header'))
def _header_present(context: dict[str, typ.Any], name: str) -> None:
    """The buffered reply carries the header, whatever its value."""
    assert name.lower() in buffered(context).headers, f"missing header {name}"


@then(parsers.parse('the response has no "{name}" header'))
def _header_absent(context: dict[str, typ.Any], name: str) -> None:
    """The buffered reply does not carry the header."""
    assert name.lower() not in buffered(context).headers, f"unexpected header {name}"


@then(parsers.parse('the JSON body has an integer "{field}"'))
def _json_body_integer(context: dict[str, typ.Any], field: str) -> None:
    """The decoded body has an integer (not boolean) value under ``field``."""
    value = buffered(context).json()[field]
    assert isinstance(value, int), f"expected an integer at {field}"
    assert not isinstance(value, bool), f"expected an integer at {field}, got a boolean"


@then(parsers.parse('the JSON body has the keys "{keys}"'))
def _json_body_keys(context: dict[str, typ.Any], keys: str) -> None:
    """The decoded body is an object with every named key."""
    document = buffered(context).json()
    wanted = {key.strip() for key in keys.split(",")}
    assert wanted <= set(document), f"missing {sorted(wanted - set(document))}; has {sorted(document)}"


# --------------------------------------------------------------------------- #
# Then: streamed responses
# --------------------------------------------------------------------------- #


@then("the stream ended with its terminating chunk")
def _stream_complete(context: dict[str, typ.Any]) -> None:
    """The chunked body closed properly rather than being dropped."""
    assert streamed(context).complete, "the connection ended without a terminating chunk"


@then(parsers.parse('the last data line is "{line}"'))
def _last_data_line(context: dict[str, typ.Any], line: str) -> None:
    """The final non-empty line of the stream is exactly ``line``."""
    assert streamed(context).lines[-1] == line, f"expected final line {line!r}"


@then("the data line before it is a usage chunk with empty choices")
def _usage_chunk(context: dict[str, typ.Any]) -> None:
    """The line preceding ``[DONE]`` is a usage chunk whose ``choices`` is ``[]``."""
    penultimate = streamed(context).lines[-2]
    assert penultimate.startswith("data: "), "expected a data frame before the last line"
    chunk = json.loads(penultimate.removeprefix("data: "))
    assert chunk["choices"] == [], "expected an empty choices list in the usage frame"
    assert "usage" in chunk, "usage frame has no usage field"


@then(parsers.parse('the terminal Gemini frame has finishReason "{reason}"'))
def _gemini_terminal(context: dict[str, typ.Any], reason: str) -> None:
    """The last ``data:`` frame carries the finish reason, and no ``[DONE]`` follows."""
    lines = streamed(context).lines
    assert lines[-1].startswith("data: {"), f"unexpected last line {lines[-1]!r}"
    frame = json.loads(lines[-1].removeprefix("data: "))
    assert frame["candidates"][0]["finishReason"] == reason, f"expected finish reason {reason!r}"
