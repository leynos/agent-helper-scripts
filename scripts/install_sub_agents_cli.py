#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["cyclopts>=4.3,<5", "pyyaml>=6,<7", "tomlkit>=0.13,<1"]
# ///
"""Install the manifest's subagents and scripts for claude, codex, droid and agy.

``install-sub-agents`` runs this. Run it alone to install without fetching
``context_pack``::

    uv run --script scripts/install_sub_agents_cli.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import cyclopts
from cyclopts import App

from agent_install.codex_config import CodexConfigError
from agent_install.install import apply_plan, plan_installation
from agent_install.manifest_yaml import load_manifest
from agent_install.model import ManifestError

#: The manifest of this checkout.
DEFAULT_MANIFEST = Path(__file__).resolve().parent.parent / "agents" / "subagents.yml"


def install(*, manifest: Path = DEFAULT_MANIFEST, home: Path | None = None) -> None:
    """Install every managed subagent and script.

    Parameters
    ----------
    manifest : Path
        The subagent manifest. Script sources are read from the ``scripts``
        directory beside it.
    home : Path or None
        Home directory to install into; by default the current user's.
    """
    plan = plan_installation(
        load_manifest(manifest), manifest.parent / "scripts", home or Path.home()
    )
    changed = apply_plan(plan)
    for path in changed:
        print(f"install-sub-agents: updated {path}")
    print(f"install-sub-agents: {len(changed)} file(s) changed")


def cli() -> None:
    """Run the command line, reporting a refused input in one line."""
    app = App(
        name="install-sub-agents",
        config=cyclopts.config.Env("INSTALL_SUB_AGENTS_", command=False),
        help="Install the managed subagents and scripts.",
    )
    app.default(install)
    try:
        app()
    except (ManifestError, CodexConfigError, OSError) as error:
        print(f"install-sub-agents: error: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    cli()
