#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["cyclopts>=4.3,<5"]
# ///
"""Fetch and verify the df12-ansible commit used by ``make parity-check``.

Examples
--------
::

    uv run --script scripts/df12_ansible_cli.py install
"""

from __future__ import annotations

from pathlib import Path
import sys

import cyclopts
from cyclopts import App

import df12_ansible_checkout as checkout

#: The pin manifest, relative to the repository root.
DEFAULT_PIN = (
    Path(__file__).resolve().parent.parent
    / "tests"
    / "agent_install_parity"
    / "pin.toml"
)


def install(*, pin: Path = DEFAULT_PIN, home: Path | None = None) -> None:
    """Fetch and verify the pinned df12-ansible commit.

    Parameters
    ----------
    pin : Path
        The manifest naming the repository and commit.
    home : Path or None
        Cache directory; by default ``~/.cache/df12-ansible``.
    """
    path = checkout.install(home or checkout.default_home(), checkout.load_pin(pin))
    print(f"df12-ansible verified at {path}")


def cli() -> None:
    """Run the command line."""
    app = App(
        name="df12-ansible",
        config=cyclopts.config.Env("DF12_ANSIBLE_", command=False),
        help="Fetch the pinned df12-ansible commit.",
    )
    app.command(install)
    try:
        app()
    except checkout.CheckoutError as error:
        print(f"df12-ansible: error: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    cli()
