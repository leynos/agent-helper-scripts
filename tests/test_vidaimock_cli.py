"""Exercise VidaiMock CLI diagnostics and installation without a remote server."""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import types
import urllib.error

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
    """Run the actual script with an isolated install directory.

    Parameters
    ----------
    home : Path
        Install directory selected through the public environment variable.
    arguments : str
        Arguments passed to the command entry point.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Captured diagnostics, output and process status.
    """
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
    """An empty install fails visibly and tells the caller how to repair it."""
    result = _run_cli(tmp_path / "empty", "verify")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "vidaimock: error:" in result.stderr, result.stderr
    assert "make vidaimock" in result.stderr, result.stderr
    assert not result.stdout, f"failed verification printed success output: {result.stdout}"


@pytest.mark.parametrize("error", [urllib.error.URLError("offline"), TimeoutError("stalled")])
def test_fetch_translates_download_failures(
    cli: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception
) -> None:
    """Transport failures become the installer's error with their URL and cause."""
    url = "https://example.invalid/release.tar.gz"

    def fail_open(requested_url: str, *, timeout: int) -> None:
        """Fail the download boundary after checking its URL and finite timeout."""
        assert requested_url == url, f"unexpected download URL: {requested_url}"
        assert timeout == cli.DOWNLOAD_TIMEOUT_SECONDS > 0, "download used the wrong timeout"
        raise error

    monkeypatch.setattr(cli.urllib.request, "urlopen", fail_open)
    with pytest.raises(cli.vidaimock_pin.VidaiMockError, match="download of .* failed") as raised:
        cli.fetch(url, tmp_path / "download")

    assert url in str(raised.value), "download diagnostic omitted the requested URL"
    assert raised.value.__cause__ is error, "download diagnostic lost the transport failure"


@pytest.mark.parametrize("command", ["install", "verify"])
def test_cli_preserves_error_notes(
    command: str,
    cli: types.ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command prints the error and each cleanup note before exiting one."""
    error = cli.vidaimock_pin.VidaiMockError("fixture failure")
    error.add_note("fixture cleanup also failed")

    def reject_platform() -> None:
        """Raise a noted installer error before any filesystem or network work."""
        raise error

    monkeypatch.setattr(cli.vidaimock_pin, "require_platform", reject_platform)
    monkeypatch.setattr(sys, "argv", [str(CLI_PATH), command])
    with pytest.raises(SystemExit) as raised:
        cli.cli()

    captured = capsys.readouterr()
    assert raised.value.code == 1, "installer errors must produce exit status one"
    assert "vidaimock: error: fixture failure" in captured.err, captured.err
    assert "vidaimock: note: fixture cleanup also failed" in captured.err, captured.err
    assert not captured.out, f"failed command printed success output: {captured.out}"


def test_install_and_verify_a_local_release(tmp_path: Path) -> None:
    """The subprocess installs verified bytes and verifies without its source archive."""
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
