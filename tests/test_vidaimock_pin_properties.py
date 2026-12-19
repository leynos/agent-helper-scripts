"""Check pin schema acceptance across generated valid and invalid manifests."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import json
from pathlib import Path
import sys
import tempfile
import types

from hypothesis import given, strategies as st
import pytest

SCRIPTS_PATH = Path(__file__).resolve().parent.parent / "scripts"
KEYS = ("version", "url", "sha256", "root", "binary", "binary_sha256")
VALUES = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789/.-_", min_size=1, max_size=24)
RELEASES = st.fixed_dictionaries(dict.fromkeys(KEYS, VALUES))


@pytest.fixture(name="vm", scope="module")
def vidaimock_pin_module() -> Iterator[types.ModuleType]:
    """Yield the pin loader using the same import path as its CLI.

    Yields
    ------
    types.ModuleType
        The runtime pin module loaded from the repository scripts directory.
    """
    sys.path.insert(0, str(SCRIPTS_PATH))
    try:
        yield importlib.import_module("vidaimock_pin")
    finally:
        sys.path.remove(str(SCRIPTS_PATH))


def _manifest(path: Path, release: dict[str, object]) -> None:
    """Write generated scalar and list values as TOML-compatible JSON literals."""
    lines = ["[release]", *(f"{key} = {json.dumps(value)}" for key, value in release.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@given(release=RELEASES)
def test_valid_pin_values_round_trip(vm: types.ModuleType, release: dict[str, str]) -> None:
    """Every complete non-empty string manifest retains its values.

    Parameters
    ----------
    vm : types.ModuleType
        The runtime pin loader.
    release : dict[str, str]
        A complete generated release table.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "pin.toml"
        _manifest(path, dict(release))
        pin = vm.load_pin(path)

    for key in KEYS:
        attribute = "archive_sha256" if key == "sha256" else key
        assert getattr(pin, attribute) == release[key], f"pin field {key} changed on load"


@given(
    release=RELEASES,
    key=st.sampled_from(KEYS),
    mutation=st.sampled_from(["missing", "extra", "empty", "non-string"]),
    replacement=st.one_of(st.integers(), st.booleans(), st.lists(st.integers(), max_size=3)),
)
def test_invalid_pin_shapes_raise_domain_errors(
    vm: types.ModuleType,
    release: dict[str, str],
    key: str,
    mutation: str,
    replacement: object,
) -> None:
    """Missing, unknown, empty and non-string values always fail the schema.

    Parameters
    ----------
    vm : types.ModuleType
        The runtime pin loader.
    release : dict[str, str]
        A valid table before one invalidating mutation.
    key : str
        The schema field to mutate.
    mutation : str
        The invalid shape to create.
    replacement : object
        A TOML-compatible value with a non-string type.
    """
    invalid: dict[str, object] = dict(release)
    if mutation == "missing":
        del invalid[key]
    elif mutation == "extra":
        invalid["unknown_field"] = "unexpected"
    else:
        invalid[key] = "" if mutation == "empty" else replacement
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "pin.toml"
        _manifest(path, invalid)
        with pytest.raises(vm.VidaiMockError, match=r"\[release\]"):
            vm.load_pin(path)
