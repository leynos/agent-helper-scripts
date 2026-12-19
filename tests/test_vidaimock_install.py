"""Unit tests for the VidaiMock installer and a subprocess check of the suite.

These cover ``scripts/vidaimock_pin.py`` with a small fabricated archive and a
fetcher that never touches the network. They are the reason ``make vidai-mock-check``
can promise that a missing or altered binary fails the gate naming
``make vidaimock``: the suite under ``tests/vidai_mock`` re-uses the same
verification. They run in ``make test``; the suite itself does not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import hashlib
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import types

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_PATH = REPOSITORY_ROOT / "scripts"
PIN_PATH = REPOSITORY_ROOT / "tests" / "vidai_mock" / "pin.toml"
BINARY_BYTES = b"#!/bin/sh\necho vidaimock-test\n"


@pytest.fixture(name="vm", scope="module")
def vidaimock_pin_module() -> Iterator[types.ModuleType]:
    """Load ``scripts/vidaimock_pin.py`` through the runtime path."""
    directory = str(SCRIPTS_PATH)
    sys.path.insert(0, directory)
    try:
        yield importlib.import_module("vidaimock_pin")
    finally:
        sys.path.remove(directory)


def _archive(path: Path, binary: bytes = BINARY_BYTES) -> None:
    """Write an archive that unpacks to ``vidaimock/vidaimock``."""
    with tarfile.open(path, "w:gz") as bundle:
        member = tarfile.TarInfo("vidaimock/vidaimock")
        member.size = len(binary)
        member.mode = 0o755
        bundle.addfile(member, io.BytesIO(binary))


def _digest(path: Path) -> str:
    """Return a file's SHA-256 digest."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(name="pin")
def fabricated_pin(vm: types.ModuleType, tmp_path: Path) -> tuple[object, Path]:
    """Return a pin for a fabricated archive, and the archive's location."""
    archive = tmp_path / "source.tar.gz"
    _archive(archive)
    pin = vm.Pin(
        version="9.9.9",
        url="https://example.invalid/vidaimock.tar.gz",
        archive_sha256=_digest(archive),
        root="vidaimock",
        binary="vidaimock",
        binary_sha256=hashlib.sha256(BINARY_BYTES).hexdigest(),
    )
    return pin, archive


def _fetcher(source: Path, calls: list[str]) -> Callable[[str, Path], None]:
    """Return a fetcher that copies ``source`` and records each URL."""

    def fetch(url: str, destination: Path) -> None:
        """Pretend to download ``url`` by copying the fabricated archive."""
        calls.append(url)
        destination.write_bytes(source.read_bytes())

    return fetch


def test_the_committed_pin_is_complete(vm: types.ModuleType) -> None:
    """The manifest the gate reads names a version, URL and both digests."""
    pin = vm.load_pin(PIN_PATH)

    assert pin.version == "0.5.0", "expected the VidaiMock 0.5.0 release"
    assert pin.url.startswith("https://github.com/vidaiUK/VidaiMock/releases/download/v0.5.0/"), (
        "expected the upstream 0.5.0 release URL"
    )
    assert len(pin.archive_sha256) == 64, "expected a 64-character archive digest"
    assert len(pin.binary_sha256) == 64, "expected a 64-character binary digest"


def test_verifying_an_absent_binary_names_the_install_target(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """An empty home fails, and the message says which target repairs it."""
    with pytest.raises(vm.BinaryAbsentError, match="Run `make vidaimock`"):
        vm.verify_binary(tmp_path / "home", pin[0])


def test_install_unpacks_a_verified_binary_and_is_idempotent(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """The first install downloads once; the second finds the release intact."""
    calls: list[str] = []
    home = tmp_path / "home"

    first = vm.install_binary(home, pin[0], _fetcher(pin[1], calls))
    second = vm.install_binary(home, pin[0], _fetcher(pin[1], calls))

    assert first == second == home.resolve() / "9.9.9" / "vidaimock" / "vidaimock", (
        "both installs must return the same versioned executable"
    )
    assert first.read_bytes() == BINARY_BYTES, "installed bytes differ from the archive"
    assert calls == [pin[0].url], "a second install must reuse the verified binary"
    assert not list(home.glob("*.partial")), "successful install left a partial download"


def test_a_changed_binary_fails_verification_and_is_replaced_by_install(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Altered bytes are an absent release: verify names the target, install repairs."""
    home = tmp_path / "home"
    binary = vm.install_binary(home, pin[0], _fetcher(pin[1], []))
    binary.write_bytes(b"#!/bin/sh\necho tampered\n")

    with pytest.raises(vm.BinaryAbsentError, match="not the pinned 9.9.9.*make vidaimock"):
        vm.verify_binary(home, pin[0])

    calls: list[str] = []
    repaired = vm.install_binary(home, pin[0], _fetcher(pin[1], calls))
    assert repaired.read_bytes() == BINARY_BYTES, "repair must restore the original executable"
    assert len(calls) == 1, "repair must download exactly once"


def test_an_archive_with_another_digest_is_never_unpacked(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """A download that is not the pinned archive leaves nothing installed."""
    other = tmp_path / "other.tar.gz"
    _archive(other, binary=b"something else")
    home = tmp_path / "home"

    with pytest.raises(vm.VidaiMockError, match="downloaded VidaiMock archive has SHA-256"):
        vm.install_binary(home, pin[0], _fetcher(other, []))

    assert not (home / "9.9.9").exists(), "unverified archive created a release directory"
    assert not list(home.glob("*.partial")), "failed verification left a partial download"


def test_a_non_executable_binary_is_rejected(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """The right bytes without the execute bit cannot start the suite."""
    home = tmp_path / "home"
    binary = vm.install_binary(home, pin[0], _fetcher(pin[1], []))
    binary.chmod(0o644)

    with pytest.raises(vm.BinaryAbsentError, match="not executable.*make vidaimock"):
        vm.verify_binary(home, pin[0])


@pytest.mark.parametrize(
    ("system", "machine"),
    [("Darwin", "arm64"), ("Linux", "aarch64"), ("Windows", "AMD64")],
)
def test_other_platforms_are_refused_clearly(
    vm: types.ModuleType, system: str, machine: str
) -> None:
    """The archive is linux x64 only; anything else is named and refused."""
    with pytest.raises(vm.VidaiMockError, match=f"not {system}/{machine}"):
        vm.require_platform(system, machine)

    vm.require_platform("Linux", "x86_64")


def test_the_home_is_overridable_by_environment(vm: types.ModuleType) -> None:
    """``VIDAI_MOCK_HOME`` relocates the install; the default is under the cache."""
    assert vm.default_home({"VIDAI_MOCK_HOME": "/elsewhere"}) == Path("/elsewhere"), (
        "VIDAI_MOCK_HOME should override the default"
    )
    assert vm.default_home({}) == Path.home() / ".cache" / "vidaimock", (
        "expected the default cache directory"
    )


def test_a_manifest_with_an_unknown_key_is_refused(
    vm: types.ModuleType, tmp_path: Path
) -> None:
    """A pin that says more or less than the loader knows is not trusted."""
    manifest = tmp_path / "pin.toml"
    manifest.write_text(PIN_PATH.read_text().replace('root = "vidaimock"', 'root = "vidaimock"\nextra = "x"'))

    with pytest.raises(vm.VidaiMockError, match="unknown keys"):
        vm.load_pin(manifest)


def test_the_suite_fails_rather_than_skips_without_the_pinned_binary(tmp_path: Path) -> None:
    """With nothing installed, the gate's suite errors naming ``make vidaimock``.

    This runs the suite in a child pytest whose install directory is empty. A
    skip would exit zero with a summary of skips; the contract is a non-zero
    exit, every test in error, and the repair instruction in the output.
    """
    environment = {**os.environ, "VIDAI_MOCK_HOME": str(tmp_path / "empty")}
    completed = subprocess.run(  # noqa: S603 - runs this repository's own suite.
        [sys.executable, "-m", "pytest", "tests/vidai_mock", "-p", "no:cacheprovider", "-q"],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )

    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "Run `make vidaimock`" in output, "missing binary should name the install target"
    assert "passed" not in output, "no tests should pass without the pin"
    assert "skipped" not in output, "an absent binary must fail the suite, not skip it"
