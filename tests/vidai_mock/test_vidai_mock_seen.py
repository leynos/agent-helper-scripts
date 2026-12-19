"""Validate the skill's request-recording claims against the pinned server.

This module supplies the steps for ``features/vidai_mock_seen.feature``. Its
scenarios check recorded methods, paths, headers and parsed messages, secret
redaction, oldest-first sequence ordering, and reading or clearing the seen
list. The module-scoped server enables ``--seen`` through ``vidai_support``;
shared request steps come from ``conftest.py``. Together they detect changes
in the recording contract documented by the vidai-mock skill."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import typing as typ

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from vidai_support import MockServer, running_server

scenarios("features/vidai_mock_seen.feature")


@pytest.fixture(scope="module")
def server(pinned_binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[MockServer]:
    """Run one binary with ``--seen`` enabled.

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
        pinned_binary, tmp_path_factory.mktemp("vidai-seen"), ["--seen"]
    ) as running:
        yield running


def _entries(context: dict[str, typ.Any]) -> list[dict[str, typ.Any]]:
    """Return the seen list the scenario last read."""
    entries = context["seen"]
    assert isinstance(entries, list), f"/seen did not return a JSON array: {entries!r}"
    return entries


def _only_entry(context: dict[str, typ.Any]) -> dict[str, typ.Any]:
    """Return the single entry the scenario expects the list to hold."""
    entries = _entries(context)
    assert len(entries) == 1, f"expected one entry, got {len(entries)}"
    return entries[0]


@given("the seen list is empty")
def _empty_seen(server: MockServer) -> None:
    """Clear whatever earlier scenarios or readiness probes recorded."""
    reply = server.request("GET", "/seen?clear=1")
    assert reply.status == 200, f"clearing /seen must return 200, got {reply.status}"


@when("I read the seen list")
def _read_seen(server: MockServer, context: dict[str, typ.Any]) -> None:
    """Fetch ``GET /seen`` and keep the decoded list."""
    reply = server.request("GET", "/seen")
    assert reply.status == 200, f"GET /seen returned {reply.status}, expected 200"
    context["seen"] = reply.json()
    context["seen_raw"] = reply.text


@when("I read the seen list with clear=1")
def _read_and_clear(server: MockServer, context: dict[str, typ.Any]) -> None:
    """Fetch ``GET /seen?clear=1``, which returns the list and then empties it."""
    reply = server.request("GET", "/seen?clear=1")
    assert reply.status == 200, f"GET /seen?clear=1 returned {reply.status}, expected 200"
    context["seen"] = reply.json()
    context["seen_raw"] = reply.text


@then(parsers.re(r"the seen list has (?P<count>\d+) (?:entry|entries)"))
def _seen_count(context: dict[str, typ.Any], count: str) -> None:
    """The list holds exactly this many recorded requests."""
    assert len(_entries(context)) == int(count), f"expected {count} recorded requests"


@then(parsers.parse('the entry has the keys "{keys}"'))
def _entry_keys(context: dict[str, typ.Any], keys: str) -> None:
    """The recorded entry carries every documented key."""
    wanted = {key.strip() for key in keys.split(",")}
    assert wanted <= set(_only_entry(context)), sorted(set(_only_entry(context)))


@then(parsers.parse('the entry\'s "{key}" is "{value}"'))
def _entry_value(context: dict[str, typ.Any], key: str, value: str) -> None:
    """A top-level key of the entry has this string value."""
    assert _only_entry(context)[key] == value, f"expected recorded {key} to equal {value!r}"


@then(parsers.parse('the entry\'s parsed message has the model "{model}"'))
def _entry_model(context: dict[str, typ.Any], model: str) -> None:
    """``message`` is the parsed request body."""
    assert _only_entry(context)["message"]["model"] == model, f"expected recorded model {model!r}"


@then(parsers.parse('the entry\'s header "{name}" is "{value}"'))
def _entry_header(context: dict[str, typ.Any], name: str, value: str) -> None:
    """A stored request header has this value."""
    assert _only_entry(context)["headers"][name] == value, (
        f"expected recorded header {name} to equal {value!r}"
    )


@then(parsers.parse('the seen list never contains "{secret}"'))
def _no_secret(context: dict[str, typ.Any], secret: str) -> None:
    """The secret appears nowhere in the serialized list."""
    assert secret not in context["seen_raw"], "a redacted value appeared in /seen"


@then(parsers.parse('the models seen, in order, are "{models}"'))
def _models_in_order(context: dict[str, typ.Any], models: str) -> None:
    """Entries are listed oldest first, as their sequence numbers show."""
    entries = _entries(context)
    assert [entry["message"]["model"] for entry in entries] == [m.strip() for m in models.split(",")], (
        "models were not recorded in request order"
    )
    assert [entry["seq"] for entry in entries] == sorted(entry["seq"] for entry in entries), (
        "sequence numbers are out of order"
    )
