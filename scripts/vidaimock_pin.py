"""Find, verify and install the pinned VidaiMock release.

The ``vidai-mock`` skill is validated against one release, pinned in
``tests/vidai_mock/pin.toml`` by the digest of the release archive and of the
unpacked binary. This module is that release's distribution: where it lives
under a home directory, whether the binary there is the pinned bytes, and
fetching and unpacking the archive when it is not. Running the behavioural
suite is the tests' concern; they only ask for a verified binary.

``verify_binary`` hashes the pinned binary, so the cost of verification is
visible at each call site. The network is used only through the injected
``Fetcher``, so a gate that calls ``verify_binary`` can never download.

The module uses the standard library only, so both the command line in
``vidaimock_cli`` and the test suite can import it without extra dependencies.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path, PurePosixPath
import platform
import tarfile
import tempfile
import tomllib
import uuid

#: The platform the pinned archive was built for.
SUPPORTED_PLATFORM = ("Linux", "x86_64")

#: The environment variable that relocates the install directory.
HOME_VARIABLE = "VIDAI_MOCK_HOME"

#: The Make target that installs the pinned release; failures name it.
INSTALL_TARGET = "make vidaimock"

#: Fetches ``url`` to ``destination``.
Fetcher = Callable[[str, Path], None]

_PIN_KEYS = frozenset({"version", "url", "sha256", "root", "binary", "binary_sha256"})


class VidaiMockError(Exception):
    """Report a pin, install or verification failure the caller should show."""


class BinaryAbsentError(VidaiMockError):
    """Report that the pinned binary is missing or is not the pinned bytes.

    This is the one failure installing repairs. A pinned binary that exists
    and cannot be read is a plain ``VidaiMockError`` instead, so an install
    never downloads over a release it could not inspect.
    """


@dataclass(frozen=True)
class Pin:
    """One pinned VidaiMock release and the digests it must have.

    Attributes
    ----------
    version
        Release version used in the install directory.
    url
        URL of the release archive.
    archive_sha256
        Expected SHA-256 digest of the archive.
    root
        Top-level directory inside the archive.
    binary
        Relative path to the executable inside ``root``.
    binary_sha256
        Expected SHA-256 digest of the executable.
    """

    version: str
    url: str
    archive_sha256: str
    root: str
    binary: str
    binary_sha256: str

    def __post_init__(self) -> None:
        """Keep release paths relative to their designated directories."""
        for field in ("version", "root", "binary"):
            value = getattr(self, field)
            path = PurePosixPath(value)
            if (
                not path.parts
                or path.is_absolute()
                or path.as_posix() != value
                or ".." in path.parts
                or "\\" in value
                or "\x00" in value
                or (field != "binary" and len(path.parts) != 1)
            ):
                raise VidaiMockError(f"invalid [release] {field} path: {value!r}")


def load_pin(path: Path) -> Pin:
    """Read the pin manifest at ``path``.

    Parameters
    ----------
    path
        TOML file containing the ``[release]`` pin table.

    Returns
    -------
    Pin
        Validated release metadata and expected digests.

    Raises
    ------
    VidaiMockError
        Raised, naming the file, when it cannot be read or parsed, lacks the
        ``[release]`` table, or has invalid fields or release paths.
    """
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise VidaiMockError(f"cannot read the VidaiMock pin {path}: {error}") from error
    release = document.get("release")
    if not isinstance(release, Mapping):
        raise VidaiMockError(f"{path} has no [release] table")
    unexpected = sorted(set(release) - _PIN_KEYS)
    missing = sorted(_PIN_KEYS - set(release))
    if unexpected or missing:
        raise VidaiMockError(
            f"{path} [release] has unknown keys {unexpected} and missing keys {missing}"
        )
    values = {key: release[key] for key in _PIN_KEYS}
    if not all(isinstance(value, str) and value for value in values.values()):
        raise VidaiMockError(f"{path} [release] values must be non-empty strings")
    return Pin(
        version=values["version"],
        url=values["url"],
        archive_sha256=values["sha256"],
        root=values["root"],
        binary=values["binary"],
        binary_sha256=values["binary_sha256"],
    )


def default_home(environment: Mapping[str, str] | None = None) -> Path:
    """Return the configured install directory or the default cache directory.

    Parameters
    ----------
    environment
        Environment mapping to inspect, or ``os.environ`` when omitted.

    Returns
    -------
    pathlib.Path
        ``VIDAI_MOCK_HOME`` when set, otherwise ``~/.cache/vidaimock``.
    """
    environment = os.environ if environment is None else environment
    configured = environment.get(HOME_VARIABLE)
    return Path(configured) if configured else Path.home() / ".cache" / "vidaimock"


def require_platform(system: str | None = None, machine: str | None = None) -> None:
    """Refuse a platform the pinned archive was not built for.

    Parameters
    ----------
    system
        Operating system name to check, or the current platform when omitted.
    machine
        Machine architecture to check, or the current architecture when omitted.

    Returns
    -------
    None
        Returns when the platform is supported.

    Raises
    ------
    VidaiMockError
        Raised, naming both platforms, on anything but Linux on x86-64.
    """
    found = (system or platform.system(), machine or platform.machine())
    if found != SUPPORTED_PLATFORM:
        raise VidaiMockError(
            f"the pinned VidaiMock archive supports {'/'.join(SUPPORTED_PLATFORM)} only,"
            f" not {'/'.join(found)}"
        )


def release_root(home: Path, pin: Pin) -> Path:
    """Return the directory the pinned release unpacks to under ``home``.

    Parameters
    ----------
    home
        Base directory for installed releases.
    pin
        Release metadata selecting the version and archive root.

    Returns
    -------
    pathlib.Path
        Resolved directory containing the release files.

    Notes
    -----
    A relative home is resolved once from the caller's working directory.
    """
    return home.resolve() / pin.version / pin.root


def binary_path(home: Path, pin: Pin) -> Path:
    """Return the release binary path without checking its contents.

    Parameters
    ----------
    home
        Base directory for installed releases.
    pin
        Release metadata selecting the binary path.

    Returns
    -------
    pathlib.Path
        Expected path of the pinned executable.
    """
    return release_root(home, pin) / pin.binary


def _sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file, read in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _checked_destination(home: Path, pin: Pin) -> Path:
    """Reject links beneath the resolved install home before reading or publishing."""
    candidate = binary_path(home, pin)
    try:
        if candidate.is_symlink() or candidate.parent.resolve() != candidate.parent:
            raise VidaiMockError(f"unexpected symbolic link in the release path: {candidate}")
    except OSError as error:
        raise VidaiMockError(f"cannot inspect the release path {candidate}: {error}") from error
    return candidate


def verify_binary(home: Path, pin: Pin) -> Path:
    """Hash the pinned binary under ``home`` and return its path.

    Parameters
    ----------
    home
        Base directory for installed releases.
    pin
        Release metadata with the expected executable digest.

    Returns
    -------
    pathlib.Path
        Path of the verified executable.

    Raises
    ------
    BinaryAbsentError
        Raised, naming ``make vidaimock``, when the binary is absent, has
        another digest, or is not executable.
    VidaiMockError
        Raised, naming the file, when the binary cannot be read.
    """
    candidate = _checked_destination(home, pin)
    if not candidate.is_file():
        raise BinaryAbsentError(
            f"VidaiMock {pin.version} is not installed: {candidate} is missing."
            f" Run `{INSTALL_TARGET}` to fetch the pinned release."
        )
    try:
        actual = _sha256(candidate)
    except OSError as error:
        raise VidaiMockError(f"cannot read the pinned binary {candidate}: {error}") from error
    if actual != pin.binary_sha256:
        raise BinaryAbsentError(
            f"VidaiMock at {candidate} is not the pinned {pin.version}: it has"
            f" SHA-256 {actual}, expected {pin.binary_sha256}."
            f" Run `{INSTALL_TARGET}` to fetch the pinned release."
        )
    if not os.access(candidate, os.X_OK):
        raise BinaryAbsentError(
            f"VidaiMock {pin.version} at {candidate} is not executable."
            f" Run `{INSTALL_TARGET}` to fetch the pinned release."
        )
    return candidate


def _download_and_unpack(home: Path, pin: Pin, fetch: Fetcher, archive: Path) -> None:
    """Fetch, verify and unpack the pinned archive."""
    try:
        fetch(pin.url, archive)
        actual = _sha256(archive)
        if actual != pin.archive_sha256:
            raise VidaiMockError(
                f"downloaded VidaiMock archive has SHA-256 {actual}, expected"
                f" {pin.archive_sha256}; nothing was unpacked"
            )
        with tempfile.TemporaryDirectory(dir=home) as staging:
            stage = Path(staging)
            with tarfile.open(archive) as bundle:
                bundle.extractall(stage / pin.version, filter="data")
            source = verify_binary(stage, pin)
            try:
                (stage / pin.version).rename(home / pin.version)
            except OSError as error:
                if error.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                    raise
                # Repair an existing install without deleting unrelated files.
                destination = _checked_destination(home, pin)
                destination.parent.mkdir(parents=True, exist_ok=True)
                source.replace(destination)
    except (OSError, tarfile.TarError) as error:
        raise VidaiMockError(f"cannot install VidaiMock: {error}") from error


def _discard(archive: Path) -> None:
    """Remove the downloaded archive, naming it when it cannot be removed."""
    try:
        archive.unlink(missing_ok=True)
    except OSError as error:
        raise VidaiMockError(f"cannot remove the downloaded archive {archive}: {error}") from error


def install_binary(home: Path, pin: Pin, fetch: Fetcher) -> Path:
    """Fetch, verify and unpack the pinned release unless it is present.

    Parameters
    ----------
    home : Path
        The directory to install under. It is created when absent.
    pin : Pin
        The release to install and the digests it must have.
    fetch : Fetcher
        Downloads the archive. This is the only step that uses the network.

    Returns
    -------
    Path
        The verified binary. Each install stages its own archive and
        publishes the whole release on first install. Repairs replace only
        the verified executable.

    Raises
    ------
    VidaiMockError
        Raised when an installed binary cannot be read, which installing
        would not repair; when ``home`` cannot be created; when the
        downloaded archive has another digest or cannot be unpacked; or when
        the unpacked binary does not match the pin. A failed install reports
        its own error, with any failure to remove the archive added as a note.
    """
    home = home.resolve()
    try:
        return verify_binary(home, pin)
    except BinaryAbsentError:
        pass
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise VidaiMockError(f"cannot create the VidaiMock home {home}: {error}") from error
    archive = home / f"vidaimock-{pin.version}.{uuid.uuid4().hex}.tar.gz.partial"
    try:
        _download_and_unpack(home, pin, fetch, archive)
    except BaseException as failure:
        # The install's own error is the one to report; a failure to remove
        # the partial archive is added to it, never raised in its place.
        try:
            _discard(archive)
        except VidaiMockError as cleanup:
            failure.add_note(str(cleanup))
        raise
    _discard(archive)
    return verify_binary(home, pin)
