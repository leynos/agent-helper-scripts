#!/usr/bin/env -S uv run python
# /// script
# requires-python = ">=3.13"
# dependencies = ["cyclopts>=4.3,<5"]
# ///
"""Install and verify the pinned VidaiMock release.

The pin lives in ``tests/vidai_mock/pin.toml``; the judgement lives in the
sibling ``vidaimock_pin`` module, which imports nothing beyond the standard
library. This module is its command line and its network boundary: ``install``
is the one command that downloads, and ``verify`` never does.

Examples
--------
Fetch and verify the pinned release, then check what is installed::

    uv run --script scripts/vidaimock_cli.py install
    uv run --script scripts/vidaimock_cli.py verify

Parameters are environment-aware, so ``VIDAI_MOCK_HOME`` relocates the
install directory (by default ``~/.cache/vidaimock``).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import urllib.error
import urllib.request

import cyclopts
from cyclopts import App

import vidaimock_pin

#: How long one download may stall before it is abandoned.
DOWNLOAD_TIMEOUT_SECONDS = 120

#: The pin manifest, relative to the repository root.
DEFAULT_PIN = Path(__file__).resolve().parent.parent / "tests" / "vidai_mock" / "pin.toml"


def fetch(url: str, destination: Path) -> None:
    """Download ``url`` to ``destination``, failing on an HTTP error.

    Parameters
    ----------
    url
        URL from the selected, repository-pinned release manifest.
    destination
        File path where the response bytes are written.

    Raises
    ------
    vidaimock_pin.VidaiMockError
        Raised, naming the URL, when the request fails or times out.
    """
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:  # noqa: S310 - URL from the selected pin, archive verified by digest.
            with destination.open("wb") as sink:
                shutil.copyfileobj(response, sink)
    except (urllib.error.URLError, TimeoutError) as error:
        raise vidaimock_pin.VidaiMockError(f"download of {url} failed: {error}") from error


def install(*, pin: Path = DEFAULT_PIN, home: Path | None = None) -> None:
    """Fetch, verify and unpack the pinned VidaiMock release.

    Parameters
    ----------
    pin
        The manifest naming the release and its digests.
    home
        Directory to install under; by default ``~/.cache/vidaimock``.

    Returns
    -------
    None
        Prints the verified binary's path. Nothing is downloaded when the
        pinned release is already present and intact.
    """
    vidaimock_pin.require_platform()
    loaded = vidaimock_pin.load_pin(pin)
    binary = vidaimock_pin.install_binary(home or vidaimock_pin.default_home(), loaded, fetch)
    print(f"VidaiMock {loaded.version} verified at {binary}")


def verify(*, pin: Path = DEFAULT_PIN, home: Path | None = None) -> None:
    """Check the installed binary against the pin without downloading.

    Parameters
    ----------
    pin
        The manifest naming the release and its digests.
    home
        Directory the release is installed under.

    Returns
    -------
    None
        Prints the verified binary's path, or fails naming ``make vidaimock``.
    """
    vidaimock_pin.require_platform()
    loaded = vidaimock_pin.load_pin(pin)
    binary = vidaimock_pin.verify_binary(home or vidaimock_pin.default_home(), loaded)
    print(f"VidaiMock {loaded.version} verified at {binary}")


def cli() -> None:
    """Run the environment-aware Cyclopts command-line interface.

    Returns
    -------
    None
        Cyclopts parses arguments and dispatches the selected command. A pin,
        install or verification failure is reported as one diagnostic line,
        followed by a note line for each note the error carries, and exits
        with status one.
    """
    app = App(
        name="vidaimock",
        config=cyclopts.config.Env("VIDAI_MOCK_", command=False),
        help="Install and verify the pinned VidaiMock release.",
    )
    app.command(install)
    app.command(verify)
    try:
        app()
    except vidaimock_pin.VidaiMockError as error:
        print(f"vidaimock: error: {error}", file=sys.stderr)
        for note in getattr(error, "__notes__", ()):
            print(f"vidaimock: note: {note}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    cli()
