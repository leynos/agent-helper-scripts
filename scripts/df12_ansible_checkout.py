"""Locate, fetch and verify the pinned df12-ansible checkout.

The commit identifier is the integrity check: a checkout is accepted only when
its ``HEAD`` is the pinned commit and its tracked files are unmodified.

``scripts/df12_ansible_cli.py`` fetches with it, and the parity gate's
``conftest.py`` verifies with it.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

#: Environment variable that relocates the cache directory.
HOME_VARIABLE = "DF12_ANSIBLE_HOME"

# Inherited from a caller such as a git hook, these outrank ``git -C``.
_LOCATION_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    }
)


class CheckoutError(RuntimeError):
    """Report a checkout that cannot be used."""


@dataclasses.dataclass(frozen=True, slots=True)
class Pin:
    """The repository and commit under comparison."""

    repository: str
    commit: str


def load_pin(path: Path) -> Pin:
    """Read the pin manifest.

    Parameters
    ----------
    path : Path
        A TOML file with ``repository`` and ``commit`` keys.

    Returns
    -------
    Pin
        The repository and commit it names.

    Raises
    ------
    OSError
        If the file cannot be read.
    tomllib.TOMLDecodeError
        If it is not valid TOML.
    KeyError
        If either key is missing.
    """
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Pin(repository=data["repository"], commit=data["commit"])


def default_home() -> Path:
    """Return the directory that holds fetched checkouts.

    Returns
    -------
    Path
        ``DF12_ANSIBLE_HOME`` if set and not empty, else
        ``~/.cache/df12-ansible``.
    """
    if configured := os.environ.get(HOME_VARIABLE):
        return Path(configured)
    return Path.home() / ".cache" / "df12-ansible"


def _git(checkout: Path, *arguments: str) -> str:
    """Run git in ``checkout`` and return its standard output."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _LOCATION_VARIABLES
    }
    try:
        result = subprocess.run(
            ["git", "-C", str(checkout), *arguments],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
            env=environment,
        )
    except (OSError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        msg = f"git {arguments[0]} failed in {checkout}: {detail.strip()}"
        raise CheckoutError(msg) from error
    return result.stdout.strip()


def verify(home: Path, pin: Pin) -> Path:
    """Return the pinned checkout without fetching anything.

    Parameters
    ----------
    home : Path
        The directory that holds fetched checkouts.
    pin : Pin
        The commit to expect.

    Returns
    -------
    Path
        The checkout, ``home / pin.commit``.

    Raises
    ------
    CheckoutError
        If it is absent, not a git checkout, at another commit or modified
        in a tracked file, or if git fails; the advice names
        ``make df12-ansible``, except where git itself fails.
    """
    checkout = home / pin.commit
    advice = f"run `make df12-ansible` to fetch {pin.commit}"
    if not (checkout / ".git").is_dir():
        msg = f"df12-ansible is not fetched at {checkout}: {advice}"
        if checkout.exists():
            msg = f"{checkout} is not a git checkout: remove it and {advice}"
        raise CheckoutError(msg)
    if _git(checkout, "rev-parse", "HEAD") != pin.commit or _git(
        checkout, "status", "--porcelain", "--untracked-files=no"
    ):
        msg = f"{checkout} is not the pinned checkout: remove it and {advice}"
        raise CheckoutError(msg)
    return checkout


def install(home: Path, pin: Pin) -> Path:
    """Fetch the pinned commit unless it is already present, then verify it.

    Parameters
    ----------
    home : Path
        The directory that holds fetched checkouts; created if absent.
    pin : Pin
        The repository and commit to fetch.

    Returns
    -------
    Path
        The verified checkout.

    Raises
    ------
    CheckoutError
        If git fails, or an existing checkout does not verify. Nothing that
        already exists at the checkout's path is removed.
    OSError
        If the cache directory cannot be written.
    """
    checkout = home / pin.commit
    if not checkout.exists():
        home.mkdir(parents=True, exist_ok=True)
        staging = home / f".{pin.commit}.partial"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        _git(staging, "init", "--quiet")
        _git(staging, "fetch", "--quiet", "--depth", "1", pin.repository, pin.commit)
        _git(staging, "checkout", "--quiet", "--detach", "FETCH_HEAD")
        staging.rename(checkout)
    return verify(home, pin)
