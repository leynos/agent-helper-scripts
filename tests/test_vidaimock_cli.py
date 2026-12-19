"""Guard the command and download contracts in ``scripts/vidaimock_cli.py``.

Subprocess tests exercise installation and verification using a fabricated local
release. Unit tests isolate the network boundary and diagnostic renderer, so
transport failures and cleanup notes cannot silently escape their CLI contract.
The real pin module verifies the fabricated release bytes throughout.
"""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
import http.client
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import types
import urllib.error
from unittest.mock import patch

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_PATH = REPOSITORY_ROOT / "scripts"
CLI_PATH = SCRIPTS_PATH / "vidaimock_cli.py"
BINARY_BYTES = b"#!/bin/sh\necho vidaimock-test\n"


@pytest.fixture(name="cli", scope="module")
def vidaimock_cli_module() -> Iterator[types.ModuleType]:
    """Load the CLI through the scripts directory used by its entry point.

    Yields
    ------
    types.ModuleType
        The real command module with its sibling pin module available.
    """
    directory = str(SCRIPTS_PATH)
    sys.path.insert(0, directory)
    try:
        yield importlib.import_module("vidaimock_cli")
    finally:
        sys.path.remove(directory)


def _run_cli(home: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the actual script with an isolated install directory."""
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("VIDAI_MOCK_")
    }
    environment["VIDAI_MOCK_HOME"] = str(home)
    return subprocess.run(  # noqa: S603 - executes the repository's CLI with fixture arguments.
        [sys.executable, str(CLI_PATH), *arguments],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_verify_missing_binary_exits_with_install_instruction(tmp_path: Path) -> None:
    """An empty install fails visibly and tells the caller how to repair it.

    Parameters
    ----------
    tmp_path : Path
        Isolated directory for the fabricated release and installation.
    """
    result = _run_cli(tmp_path / "empty", "verify")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "vidaimock: error:" in result.stderr, result.stderr
    assert "make vidaimock" in result.stderr, result.stderr
    assert not result.stdout, f"failed verification printed success output: {result.stdout}"


@pytest.mark.parametrize("error", [urllib.error.URLError("offline"), TimeoutError("stalled")])
def test_fetch_translates_download_failures(
    cli: types.ModuleType, tmp_path: Path, error: Exception
) -> None:
    """Transport failures become the installer's error with their URL and cause.

    Parameters
    ----------
    cli : types.ModuleType
        The real CLI module loaded through its runtime import path.
    tmp_path : Path
        Isolated directory for the fabricated release and installation.
    error : Exception
        Transport failure injected at the download boundary.
    """
    url = "https://example.invalid/release.tar.gz"

    def fail_open(requested_url: str, *, timeout: int) -> None:
        """Fail the download boundary after checking its URL and finite timeout."""
        assert requested_url == url, f"unexpected download URL: {requested_url}"
        assert timeout == cli.DOWNLOAD_TIMEOUT_SECONDS > 0, "download used the wrong timeout"
        raise error

    with (
        patch.object(cli.urllib.request, "urlopen", side_effect=fail_open),
        pytest.raises(cli.vidaimock_pin.VidaiMockError, match="download of .* failed") as raised,
    ):
        cli.fetch(url, tmp_path / "download")

    assert url in str(raised.value), "download diagnostic omitted the requested URL"
    assert raised.value.__cause__ is error, "download diagnostic lost the transport failure"


@pytest.mark.parametrize("command", ["install", "verify"])
def test_cli_preserves_error_notes(
    command: str,
    cli: types.ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command prints the error and each cleanup note before exiting one.

    Parameters
    ----------
    command : str
        CLI command whose diagnostic contract is exercised.
    cli : types.ModuleType
        The real CLI module loaded through its runtime import path.
    capsys : pytest.CaptureFixture[str]
        Capture for command output and diagnostics.
    """
    error = cli.vidaimock_pin.VidaiMockError("fixture failure")
    error.add_note("fixture cleanup also failed")

    def reject_platform() -> None:
        """Raise a noted installer error before any filesystem or network work."""
        raise error

    dispatch = cli.App.__call__

    def invoke_with_tokens(app: object) -> object:
        """Dispatch explicit test tokens through the real Cyclopts parser."""
        return dispatch(app, [command])

    with (
        patch.object(cli.vidaimock_pin, "require_platform", side_effect=reject_platform),
        patch.object(cli.App, "__call__", autospec=True, side_effect=invoke_with_tokens),
        pytest.raises(SystemExit) as raised,
    ):
        cli.cli()

    captured = capsys.readouterr()
    assert raised.value.code == 1, "installer errors must produce exit status one"
    assert "vidaimock: error: fixture failure" in captured.err, captured.err
    assert "vidaimock: note: fixture cleanup also failed" in captured.err, captured.err
    assert not captured.out, f"failed command printed success output: {captured.out}"


def test_install_and_verify_a_local_release(tmp_path: Path) -> None:
    """The subprocess installs verified bytes and verifies without its source archive.

    Parameters
    ----------
    tmp_path : Path
        Isolated directory for the fabricated release and installation.
    """
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        member = tarfile.TarInfo("vidaimock/vidaimock")
        member.size = len(BINARY_BYTES)
        member.mode = 0o755
        bundle.addfile(member, io.BytesIO(BINARY_BYTES))
    manifest = tmp_path / "pin.toml"
    manifest.write_text(
        '[release]\nversion = "9.9.9"\n'
        f'url = "{archive.as_uri()}"\n'
        f'sha256 = "{hashlib.sha256(archive.read_bytes()).hexdigest()}"\n'
        'root = "vidaimock"\nbinary = "vidaimock"\n'
        f'binary_sha256 = "{hashlib.sha256(BINARY_BYTES).hexdigest()}"\n'
    )
    home = tmp_path / "install"
    installed = _run_cli(home, "install", "--pin", str(manifest))
    assert installed.returncode == 0, installed.stdout + installed.stderr
    binary = home / "9.9.9" / "vidaimock" / "vidaimock"
    assert binary.read_bytes() == BINARY_BYTES, "CLI installed different binary bytes"
    assert str(binary) in installed.stdout, installed.stdout
    archive.unlink()

    for command in ("verify", "install"):
        result = _run_cli(home, command, "--pin", str(manifest))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "VidaiMock 9.9.9 verified" in result.stdout, result.stdout
        assert str(binary) in result.stdout, result.stdout

    failed = _run_cli(tmp_path / "another-install", "install", "--pin", str(manifest))
    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "vidaimock: error:" in failed.stderr, failed.stderr
    assert f"download of {archive.as_uri()} failed" in failed.stderr, failed.stderr
    assert not failed.stdout, f"failed install printed success output: {failed.stdout}"


@pytest.mark.parametrize(
    "error", [http.client.IncompleteRead(b"partial", 20), http.client.HTTPException("bad body")]
)
def test_fetch_translates_http_body_read_failures(
    cli: types.ModuleType, tmp_path: Path, error: http.client.HTTPException
) -> None:
    """An interrupted HTTP body produces the same diagnostic as an opening failure.

    Parameters
    ----------
    cli : types.ModuleType
        The real CLI module loaded through its runtime import path.
    tmp_path : Path
        Isolated directory for the fabricated release and installation.
    error : Exception
        Transport failure injected at the download boundary.
    """
    url = "https://example.invalid/release.tar.gz"
    with (
        io.BytesIO(b"partial") as response,
        patch.object(response, "read", side_effect=error),
        patch.object(cli.urllib.request, "urlopen", return_value=response) as opened,
        pytest.raises(cli.vidaimock_pin.VidaiMockError, match="download of .* failed") as raised,
    ):
        cli.fetch(url, tmp_path / "download")

    opened.assert_called_once_with(url, timeout=cli.DOWNLOAD_TIMEOUT_SECONDS)
    assert url in str(raised.value), "body-read diagnostic omitted the download URL"
    assert raised.value.__cause__ is error, "body-read diagnostic lost the HTTP failure"
