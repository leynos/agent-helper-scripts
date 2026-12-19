"""Check the VidaiMock pin loader against generated release manifests.

The ``load_pin`` function in ``scripts/vidaimock_pin.py`` reads each generated
manifest. Complete tables preserve their string values and safe relative paths. Schema
mutations cover missing or unknown keys and empty or non-string values. Path
mutations cover traversal, absolute paths and ambiguous separators in the
version, archive root and binary fields. Each invalid manifest must raise the
loader's domain error with a release-table diagnostic.

These properties run in ``make test`` and use temporary manifests without
fetching a release or running the behavioural server suite.
"""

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
COMPONENTS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789.-_", min_size=1, max_size=24
).filter(lambda value: value not in {".", ".."})
BINARY_PATHS = st.lists(COMPONENTS, min_size=1, max_size=4).map("/".join)
RELEASES = st.fixed_dictionaries(
    {
        **dict.fromkeys(KEYS, VALUES),
        "version": COMPONENTS,
        "root": COMPONENTS,
        "binary": BINARY_PATHS,
    }
)
UNSAFE_PATHS = st.sampled_from(
    [".", "..", "../escape", "/absolute", "a//b", "a/", "./a", "a/../b", "a\\b"]
)
UNSAFE_PATH_CASES = st.one_of(
    st.tuples(st.sampled_from(["version", "root", "binary"]), UNSAFE_PATHS),
    st.tuples(
        st.sampled_from(["version", "root"]),
        st.lists(COMPONENTS, min_size=2, max_size=4).map("/".join),
    ),
)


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


def _mutate(invalid: dict[str, object], key: str, mutation: str, replacement: object) -> None:
    """Apply one invalidating schema mutation to a complete release table."""
    match mutation:
        case "missing":
            del invalid[key]
        case "extra":
            invalid["unknown_field"] = "unexpected"
        case "empty":
            invalid[key] = ""
        case "non-string":
            invalid[key] = replacement
        case _:
            raise ValueError(f"unknown pin mutation {mutation!r}")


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
    _mutate(invalid, key, mutation, replacement)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "pin.toml"
        _manifest(path, invalid)
        with pytest.raises(vm.VidaiMockError, match=r"\[release\]"):
            vm.load_pin(path)


@given(release=RELEASES, case=UNSAFE_PATH_CASES)
def test_unsafe_release_paths_raise_domain_errors(
    vm: types.ModuleType, release: dict[str, str], case: tuple[str, str]
) -> None:
    """Path fields reject traversal, absolute paths and unsafe components.

    Parameters
    ----------
    vm : types.ModuleType
        The runtime pin loader.
    release : dict[str, str]
        A valid release table before its path field changes.
    case : tuple[str, str]
        A field and path that violates its containment or component contract.
    """
    key, unsafe = case
    invalid: dict[str, object] = dict(release)
    invalid[key] = unsafe
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "pin.toml"
        _manifest(path, invalid)
        with pytest.raises(vm.VidaiMockError, match=r"\[release\]"):
            vm.load_pin(path)
