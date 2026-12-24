"""The shell half of ``install-sub-agents``: fetching ``context_pack``.

``install_context_pack`` chooses a release for the host, checks it against the
published checksum and installs ``mcp-context-pack``. These run the whole entry
point, ``install-sub-agents``, on a ``PATH`` holding only recording stubs and
the few system tools the script needs, so no real ``uv``, ``vendcurl`` or
network can be reached. The Python installer it runs first is stubbed out here;
``test_install_sub_agents_behaviour.py`` runs the two together.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RELEASES = "https://github.com/AmirTlinov/context_pack/releases"
LINUX_X86 = "mcp-context-pack-x86_64-unknown-linux-gnu.tar.gz"

#: The system tools the script calls; anything else must come from a stub.
_TOOLS = ("awk", "bash", "chmod", "cmp", "cp", "dirname", "mkdir", "mktemp", "rm")

# Records its arguments, then plays a download: the last argument is the file.
_FETCH = """
for dest; do :; done
case $dest in
  *"$FAIL_DOWNLOAD") echo "download failed" >&2; exit 22 ;;
  *checksums.sha256) printf '%s\\n' "$CHECKSUMS" > "$dest" ;;
  *) echo archive > "$dest" ;;
esac
"""
_STUBS = {
    "uname": 'case $1 in -s) echo "$UNAME_S" ;; -m) echo "$UNAME_M" ;; esac\n',
    "tar": 'echo "tar $*" >> "$LOG"\nprintf "%s\\n" "$PAYLOAD" > "$4/mcp-context-pack"\n',
    "vendcurl": 'echo "vendcurl $*" >> "$LOG"\n' + _FETCH,
    # ``uv run`` is the Python installer; ``uv tool run`` is vendcurl.
    "uv": 'echo "uv $*" >> "$LOG"\n'
    'if [ "$1" = run ]; then exit "$INSTALLER_STATUS"; fi\n' + _FETCH,
}


class Host:
    """A temporary home and the stubbed ``PATH`` the script runs on."""

    def __init__(self, root: Path) -> None:
        """Create the stubs and the tool links under ``root``."""
        self.home = root / "home"
        self.bin = root / "bin"
        self.log = root / "log"
        self.installed = self.home / ".local/bin/mcp-context-pack"
        self.home.mkdir()
        self.bin.mkdir()
        for tool in _TOOLS:
            found = shutil.which(tool)
            assert found, f"the system has no {tool}"
            (self.bin / tool).symlink_to(found)
        for name, body in _STUBS.items():
            (self.bin / name).write_text(f"#!/bin/sh\n{body}")
            (self.bin / name).chmod(0o755)

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        """Run the entry point with ``env`` over the defaults."""
        archives = (
            LINUX_X86,
            "mcp-context-pack-aarch64-apple-darwin.tar.gz",
        )
        defaults = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "LOG": str(self.log),
            "UNAME_S": "Linux",
            "UNAME_M": "x86_64",
            "PAYLOAD": "new binary",
            "CHECKSUMS": "\n".join(f"sum-{name}  {name}" for name in archives),
            "FAIL_DOWNLOAD": "no-such-file",
            "INSTALLER_STATUS": "0",
        }
        bash = shutil.which("bash")
        assert bash, "the system has no bash"
        return subprocess.run(
            [bash, str(REPO_ROOT / "install-sub-agents")],
            env={**defaults, **env},
            cwd=self.home,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def calls(self, *commands: str) -> list[list[str]]:
        """Return the recorded arguments of the named stubs, in order."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line.split() for line in lines if line.split()[0] in commands]


@pytest.fixture
def host(tmp_path: Path) -> Host:
    """Return a clean simulated host."""
    return Host(tmp_path)


def _assert_downloads(
    calls: list[list[str]], prefix: list[str], base: str, archive: str
) -> None:
    """Assert the two downloads, the second verified against the checksum."""
    checksums, release = calls
    size = len(prefix)
    assert checksums[:size] == prefix, "wrong command for the checksums"
    assert checksums[size] == f"{base}/checksums.sha256", "wrong checksums URL"
    assert checksums[size + 1].endswith("/checksums.sha256"), "wrong destination"
    assert len(checksums) == size + 2, f"extra arguments: {checksums}"
    assert release[:size] == prefix, "wrong command for the archive"
    assert release[size : size + 3] == [
        "--sha256",
        f"sum-{archive}",
        f"{base}/{archive}",
    ], "the archive must be checked against its own line"
    assert release[size + 3].endswith(f"/{archive}"), "wrong destination"


def test_the_release_is_downloaded_verified_and_installed(host: Host) -> None:
    """``vendcurl`` gets the URLs and checksum, and the binary is executable."""
    result = host.run()

    assert result.returncode == 0, result.stderr
    _assert_downloads(
        host.calls("vendcurl"), ["vendcurl"], f"{RELEASES}/latest/download", LINUX_X86
    )
    (unpack,) = host.calls("tar")
    assert unpack[1] == "-xzf", "the archive should be unpacked"
    assert unpack[2].endswith(f"/{LINUX_X86}"), "the wrong file was unpacked"
    assert host.installed.read_text() == "new binary\n", "wrong binary"
    assert stat.S_IMODE(host.installed.stat().st_mode) == 0o755, "wrong mode"
    assert (host.home / "context").is_dir(), "the context directory is missing"
    assert not Path(unpack[4]).exists(), "the temporary directory remains"


def test_the_repository_version_and_directory_can_be_chosen(host: Host) -> None:
    """A pinned version has its own release URL."""
    result = host.run(
        CONTEXT_PACK_REPO="someone/fork",
        CONTEXT_PACK_VERSION="v1.2.3",
        CONTEXT_PACK_INSTALL_DIR=str(host.home / "elsewhere"),
        UNAME_S="Darwin",
        UNAME_M="arm64",
    )

    assert result.returncode == 0, result.stderr
    _assert_downloads(
        host.calls("vendcurl"),
        ["vendcurl"],
        "https://github.com/someone/fork/releases/download/v1.2.3",
        "mcp-context-pack-aarch64-apple-darwin.tar.gz",
    )
    assert (host.home / "elsewhere/mcp-context-pack").is_file(), "not installed there"
    assert not host.installed.exists(), "installed in the default directory too"


@pytest.mark.parametrize(
    ("env", "version"),
    [({}, "0.1.0"), ({"VENDCURL_VERSION": "9.8.7"}, "9.8.7")],
    ids=["default", "chosen"],
)
def test_without_vendcurl_it_runs_through_uv(
    host: Host, env: dict[str, str], version: str
) -> None:
    """A bare host has ``uv`` only."""
    (host.bin / "vendcurl").unlink()

    result = host.run(**env)

    assert result.returncode == 0, result.stderr
    downloads = [call for call in host.calls("uv") if call[1] == "tool"]
    _assert_downloads(
        downloads,
        ["uv", "tool", "run", f"vendcurl=={version}"],
        f"{RELEASES}/latest/download",
        LINUX_X86,
    )
    assert host.installed.read_text() == "new binary\n", "not installed"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        (
            {"CHECKSUMS": "abc  mcp-context-pack-other.tar.gz"},
            f"Error: checksum for {LINUX_X86} not found in checksums.sha256",
        ),
        ({"UNAME_S": "Plan9"}, "unsupported OS for context_pack: Plan9"),
        ({"UNAME_M": "mips"}, "unsupported architecture for context_pack: mips"),
        ({"FAIL_DOWNLOAD": "checksums.sha256"}, "download failed"),
        ({"FAIL_DOWNLOAD": ".tar.gz"}, "download failed"),
    ],
    ids=["no-checksum", "os", "architecture", "checksums-fetch", "archive-fetch"],
)
def test_a_release_that_cannot_be_verified_is_not_installed(
    host: Host, env: dict[str, str], message: str
) -> None:
    """The run fails, says why, and writes no binary."""
    result = host.run(**env)

    assert result.returncode != 0, result.stdout
    assert message in result.stderr, result.stderr
    assert not host.installed.exists(), "a binary was written"
    assert not host.calls("tar"), "something was unpacked"


@pytest.mark.parametrize(
    "present", ["old binary\n", "new binary\n"], ids=["different", "same"]
)
def test_an_existing_binary_is_replaced_only_when_it_differs(
    host: Host, present: str
) -> None:
    """An unchanged binary keeps its modification time; the mode is corrected."""
    host.installed.parent.mkdir(parents=True)
    host.installed.write_text(present)
    host.installed.chmod(0o600)
    os.utime(host.installed, ns=(1_000_000_000, 1_000_000_000))

    result = host.run()

    assert result.returncode == 0, result.stderr
    assert host.installed.read_text() == "new binary\n", "wrong content"
    assert stat.S_IMODE(host.installed.stat().st_mode) == 0o755, "wrong mode"
    untouched = host.installed.stat().st_mtime_ns == 1_000_000_000
    assert untouched is (present == "new binary\n"), "wrong modification time"


def test_without_uv_nothing_is_done(host: Host) -> None:
    """``uv`` runs the installer, so its absence is reported first."""
    (host.bin / "uv").unlink()

    result = host.run()

    assert result.returncode == 1, result.stdout
    assert "Error: uv is required" in result.stderr, result.stderr
    assert not host.calls("vendcurl"), "context_pack was fetched"


def test_a_failed_installer_stops_before_context_pack(host: Host) -> None:
    """The installer runs first, on the script beside the entry point."""
    result = host.run(INSTALLER_STATUS="3")

    assert result.returncode == 3, result.stderr
    assert host.calls("uv") == [
        ["uv", "run", "--script", f"{REPO_ROOT}/scripts/install_sub_agents_cli.py"]
    ], "wrong installer command"
    assert "Updated Codex" not in result.stdout, "success was reported"
    assert not host.calls("vendcurl"), "context_pack was fetched"
