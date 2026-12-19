"""Unit tests for the VidaiMock installer and a subprocess check of the suite.

These cover ``scripts/vidaimock_pin.py`` with a small fabricated archive and a
fetcher that never touches the network. They are the reason ``make vidai-mock-check``
can promise that a missing or altered binary fails the gate naming
``make vidaimock``: the suite under ``tests/vidai_mock`` re-uses the same
verification. They run in ``make test``; the suite itself does not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
from dataclasses import replace
import hashlib
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import types
from unittest.mock import patch

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_PATH = REPOSITORY_ROOT / "scripts"
PIN_PATH = REPOSITORY_ROOT / "tests" / "vidai_mock" / "pin.toml"
BINARY_BYTES = b"#!/bin/sh\necho vidaimock-test\n"


@pytest.fixture(name="vm", scope="module")
def vidaimock_pin_module() -> Iterator[types.ModuleType]:
    """Load the installer module through its normal runtime import path.

    Yields
    ------
    types.ModuleType
        Imported ``vidaimock_pin`` module for installer tests.
    """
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
    """Create a pin and archive fixture without using the network.

    Parameters
    ----------
    vm
        Imported installer module that constructs the pin value.
    tmp_path
        Per-test temporary directory for the fabricated archive.

    Returns
    -------
    tuple[object, pathlib.Path]
        Pin value and path to its local archive.
    """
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
    """Check the committed manifest's version, release URL and digests.

    Parameters
    ----------
    vm
        Imported installer module under test.
    """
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
    """Check that an empty install home reports its repair target.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the empty install home.
    """
    with pytest.raises(vm.BinaryAbsentError, match="Run `make vidaimock`"):
        vm.verify_binary(tmp_path / "home", pin[0])


def test_install_unpacks_a_verified_binary_and_is_idempotent(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Check installation, archive cleanup and repeated-install reuse.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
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
    """Check that verification rejects altered bytes and install repairs them.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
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
    """Check that a mismatched archive is rejected before extraction.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used for the alternate archive and install home.
    """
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
    """Check that a matching but non-executable binary is rejected.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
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
    """Check that unsupported platform names appear in the error.

    Parameters
    ----------
    vm
        Imported installer module under test.
    system
        Unsupported operating system supplied to the platform check.
    machine
        Unsupported architecture supplied to the platform check.
    """
    with pytest.raises(vm.VidaiMockError, match=f"not {system}/{machine}"):
        vm.require_platform(system, machine)

    vm.require_platform("Linux", "x86_64")


def test_the_home_is_overridable_by_environment(vm: types.ModuleType) -> None:
    """Check the configured install home and default cache location.

    Parameters
    ----------
    vm
        Imported installer module under test.
    """
    assert vm.default_home({"VIDAI_MOCK_HOME": "/elsewhere"}) == Path("/elsewhere"), (
        "VIDAI_MOCK_HOME should override the default"
    )
    assert vm.default_home({}) == Path.home() / ".cache" / "vidaimock", (
        "expected the default cache directory"
    )


def test_invalid_utf8_names_the_manifest(vm: types.ModuleType, tmp_path: Path) -> None:
    """Report a decoding failure through the pin loader's public error type.

    Parameters
    ----------
    vm
        Imported installer module under test.
    tmp_path
        Per-test directory for the malformed manifest.
    """
    manifest = tmp_path / "invalid.toml"
    manifest.write_bytes(b"[release]\n# \xff")

    with pytest.raises(vm.VidaiMockError) as error:
        vm.load_pin(manifest)

    assert str(manifest) in str(error.value), "expected the failing manifest path"
    assert isinstance(error.value.__cause__, UnicodeDecodeError), "expected a decoding failure"


def test_a_manifest_with_an_unknown_key_is_refused(
    vm: types.ModuleType, tmp_path: Path
) -> None:
    """Check that the manifest loader rejects unknown fields.

    Parameters
    ----------
    vm
        Imported installer module under test.
    tmp_path
        Per-test directory for the modified manifest.
    """
    manifest = tmp_path / "pin.toml"
    manifest.write_text(PIN_PATH.read_text().replace('root = "vidaimock"', 'root = "vidaimock"\nextra = "x"'))

    with pytest.raises(vm.VidaiMockError, match="unknown keys"):
        vm.load_pin(manifest)


@contextlib.contextmanager
def _deny_cleanup(home: Path) -> Iterator[list[Path]]:
    """Record and refuse only the current install's partial archive removal."""
    archives: list[Path] = []
    unlink = Path.unlink

    def fail_partial_cleanup(path: Path, *, missing_ok: bool = False) -> None:
        """Leave unrelated cleanup operations intact."""
        if path.parent == home and path.suffix == ".partial":
            archives.append(path)
            raise OSError("partial cleanup denied")
        unlink(path, missing_ok=missing_ok)

    with patch.object(Path, "unlink", fail_partial_cleanup):
        yield archives


def test_failed_download_cleanup_adds_a_note_to_the_download_error(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Preserve a download failure when removing its partial archive also fails.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
    home = tmp_path / "home"

    def failed_fetch(url: str, destination: Path) -> None:
        """Raise the installer error for a failed download."""
        raise vm.VidaiMockError(f"download of {url} failed")

    with _deny_cleanup(home) as archives:
        with pytest.raises(vm.VidaiMockError, match="download of .* failed") as caught:
            vm.install_binary(home, pin[0], failed_fetch)

    (archive,) = archives
    assert any("partial cleanup denied" in note and str(archive) in note for note in caught.value.__notes__), (
        "download error should carry a note naming the archive cleanup failure"
    )


def test_successful_install_with_failed_cleanup_reports_the_archive(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Report cleanup failure after unpacking instead of returning success.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
    home = tmp_path / "home"
    with _deny_cleanup(home) as archives:
        with pytest.raises(vm.VidaiMockError, match="cannot remove the downloaded archive") as caught:
            vm.install_binary(home, pin[0], _fetcher(pin[1], []))

    (archive,) = archives
    assert str(archive) in str(caught.value), "cleanup error should identify the partial archive"


def test_binary_read_error_is_not_reported_as_an_absent_binary(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Preserve an I/O failure while hashing an installed binary.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the install home.
    """
    home = tmp_path / "home"
    vm.install_binary(home, pin[0], _fetcher(pin[1], []))

    with patch.object(vm, "_sha256", side_effect=OSError("read denied")):
        with pytest.raises(vm.VidaiMockError, match="cannot read the pinned binary") as caught:
            vm.verify_binary(home, pin[0])

    assert not isinstance(caught.value, vm.BinaryAbsentError), (
        "a binary read error must not be classified as an absent or altered binary"
    )


def test_relative_home_is_resolved_from_the_callers_working_directory(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Resolve a relative release home before child working directories change.

    Parameters
    ----------
    vm
        Imported installer module under test.
    pin
        Fabricated release pin and source archive.
    tmp_path
        Per-test directory used as the caller's working directory.
    """
    with contextlib.chdir(tmp_path):
        actual = vm.release_root(Path("relative-home"), pin[0])

    expected = (tmp_path / "relative-home").resolve() / "9.9.9" / "vidaimock"
    assert actual.is_absolute(), "relative home should produce an absolute release path"
    assert actual == expected, "release path should be resolved from the caller's working directory"


def test_the_suite_fails_rather_than_skips_without_the_pinned_binary(tmp_path: Path) -> None:
    """Check that the suite fails and names its install target when the pin is absent.

    Parameters
    ----------
    tmp_path
        Per-test directory containing the empty install home.

    Notes
    -----
    The suite runs in a child pytest process with an empty install directory.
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


@pytest.mark.parametrize("version", ["", ".", "..", "a/b", "/absolute", "v/", "v\\x", "v\x00x"])
def test_direct_pin_rejects_invalid_versions(
    vm: types.ModuleType, pin: tuple[object, Path], version: str
) -> None:
    """Reject invalid directory names before any installation starts.

    Parameters
    ----------
    vm : types.ModuleType
        Installer under test.
    pin : tuple[object, Path]
        Valid local release to modify.
    version : str
        Invalid version component.
    """
    with pytest.raises(vm.VidaiMockError, match="version"):
        replace(pin[0], version=version)


def test_overlapping_installs_keep_independent_archives(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """Finish a second install while the first download awaits verification.

    Parameters
    ----------
    vm : types.ModuleType
        Installer under test.
    pin : tuple[object, Path]
        Pinned release and its local archive.
    tmp_path : Path
        Isolated home shared by both installations.
    """
    home = tmp_path / "home"
    sibling = vm.release_root(home, pin[0]) / "unrelated"
    sibling.parent.mkdir(parents=True)
    sibling.write_bytes(b"keep")
    paths: list[Path] = []

    def download(_url: str, destination: Path) -> None:
        """Finish the overlapping request before returning to the first installer."""
        paths.append(destination)
        destination.write_bytes(pin[1].read_bytes())
        if len(paths) == 1:
            inner = vm.install_binary(home, pin[0], download)
            assert inner.read_bytes() == BINARY_BYTES, "second install published incorrect bytes"
            assert destination.is_file(), "second install removed the first download"

    outer = vm.install_binary(home, pin[0], download)
    assert len(set(paths)) == 2, f"expected two independent downloads, got {paths}"
    assert outer.read_bytes() == BINARY_BYTES, "first install published incorrect bytes"
    assert sibling.read_bytes() == b"keep", "install removed another file in the release tree"
    assert not any(path.exists() for path in paths), f"partial downloads remain from {paths}"


def test_install_refuses_a_redirected_release_directory(
    vm: types.ModuleType, pin: tuple[object, Path], tmp_path: Path
) -> None:
    """A linked version directory must never redirect installation.

    Parameters
    ----------
    vm : types.ModuleType
        Installer under test.
    pin : tuple[object, Path]
        Pinned release and its local archive.
    tmp_path : Path
        Parent of the isolated home and neighbouring directory.
    """
    home = tmp_path / "home"
    home.mkdir()
    neighbour = tmp_path / "other"
    neighbour.mkdir()
    (home / "9.9.9").symlink_to(neighbour, target_is_directory=True)
    calls: list[str] = []
    with pytest.raises(vm.VidaiMockError, match="symbolic link"):
        vm.install_binary(home, pin[0], _fetcher(pin[1], calls))
    assert not calls, f"unexpected downloads for a redirected directory: {calls}"
    assert not list(neighbour.iterdir()), "a redirected install wrote outside its home"
