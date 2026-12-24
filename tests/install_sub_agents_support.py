"""A simulated host on which to run ``install-sub-agents`` as a whole.

``test_install_sub_agents_behaviour.py`` and
``test_install_sub_agents_config.py`` share it. Only the download tools are
stubbed, and the home directory is temporary.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

REPO_ROOT = Path(__file__).resolve().parents[1]

_STUBS = {
    "vendcurl": """
for arg; do dest=$arg; done
case $dest in
  *checksums.sha256) printf 'abc  mcp-context-pack-%s\\n' \\
    x86_64-unknown-linux-gnu.tar.gz aarch64-unknown-linux-gnu.tar.gz \\
    x86_64-apple-darwin.tar.gz aarch64-apple-darwin.tar.gz > "$dest" ;;
  *) : > "$dest" ;;
esac
""",
    "tar": 'echo binary > "$4/mcp-context-pack"\n',
}


def _uv_setting(command: str, directory: str) -> str:
    """Return a uv directory, so a temporary HOME does not empty uv's caches."""
    result = subprocess.run(
        ["uv", command, directory], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def simulated_host(root: Path) -> dict[str, object]:
    """Create the stubs and describe a host whose home is under ``root``.

    Parameters
    ----------
    root : Path
        An existing directory that does not yet hold ``stubs``.

    Returns
    -------
    dict[str, object]
        ``home`` and ``checkout``, as paths that are not yet created, and
        ``env``, the environment for :func:`install_sub_agents`.
    """
    stubs = root / "stubs"
    stubs.mkdir()
    for name, body in _STUBS.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}")
        (stubs / name).chmod(0o755)
    home = root / "home"
    checkout = root / "checkout"
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
        "UV_CACHE_DIR": _uv_setting("cache", "dir"),
        "UV_PYTHON_INSTALL_DIR": _uv_setting("python", "dir"),
        "INSTALL_SUB_AGENTS_MANIFEST": str(checkout / "subagents.yml"),
    }
    # Either would send writes outside the temporary home.
    for variable in ("CONTEXT_PACK_INSTALL_DIR", "INSTALL_SUB_AGENTS_HOME"):
        env.pop(variable, None)
    return {"home": home, "checkout": checkout, "env": env}


def install_sub_agents(host: dict[str, object]) -> subprocess.CompletedProcess[str]:
    """Run the entry point on ``host``.

    Parameters
    ----------
    host : dict[str, object]
        The value of :func:`simulated_host`; its ``home`` directory must
        exist, and its ``env`` is the whole environment of the run.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished run, successful or not, with its output captured.
    """
    return subprocess.run(
        [str(REPO_ROOT / "install-sub-agents")],
        env=host["env"],  # type: ignore[arg-type]
        cwd=Path(str(host["home"])),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
