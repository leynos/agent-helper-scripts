"""The pinned df12-ansible checkout, exercised against local repositories.

The parity gate trusts whatever ``scripts/df12_ansible_checkout.py`` accepts, so
these check its fetching and every refusal, and the exit status of
``scripts/df12_ansible_cli.py``, without a network.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import df12_ansible_checkout as checkout


def _git(repository: Path, *arguments: str) -> str:
    """Run git in ``repository`` with a fixed identity and no user settings."""
    command = ["git", "-C", str(repository), "-c", "user.name=t"]
    command += ["-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    completed = subprocess.run(
        [*command, *arguments],
        check=True,
        capture_output=True,
        text=True,
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_CONFIG_GLOBAL": os.devnull,
        },
    )
    return completed.stdout.strip()


def _commit(repository: Path, text: str) -> str:
    """Commit ``text`` as the tracked file and return the new ``HEAD``."""
    (repository / "file").write_text(text)
    _git(repository, "add", "file")
    _git(repository, "commit", "--quiet", "-m", text)
    return _git(repository, "rev-parse", "HEAD")


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    """Return a repository with one commit to pin."""
    repository = tmp_path / "upstream"
    repository.mkdir()
    _git(repository, "init", "--quiet")
    _commit(repository, "pinned\n")
    return repository


@pytest.fixture
def pin(upstream: Path) -> checkout.Pin:
    """Pin the commit of the local repository."""
    return checkout.Pin(str(upstream), _git(upstream, "rev-parse", "HEAD"))


def test_install_fetches_once_and_verifies(tmp_path: Path, pin: checkout.Pin) -> None:
    """A second call needs no repository to fetch from."""
    home = tmp_path / "cache"

    path = checkout.install(home, pin)
    gone = checkout.Pin(str(tmp_path / "gone"), pin.commit)

    assert checkout.install(home, gone) == path, "it should not fetch again"
    assert checkout.verify(home, pin) == path, "the checkout should verify"
    assert (path / "file").read_text() == "pinned\n", "wrong content"


def test_an_absent_checkout_is_refused(tmp_path: Path, pin: checkout.Pin) -> None:
    """The message names the command that fetches it."""
    with pytest.raises(checkout.CheckoutError, match="run `make df12-ansible`"):
        checkout.verify(tmp_path / "cache", pin)


@pytest.mark.parametrize("damage", ["another-commit", "modified"])
def test_a_changed_checkout_is_refused(
    tmp_path: Path, pin: checkout.Pin, damage: str
) -> None:
    """Both the commit and the tracked files must be as pinned."""
    path = checkout.install(tmp_path / "cache", pin)
    if damage == "modified":
        (path / "file").write_text("edited\n")
    else:
        _commit(path, "newer\n")

    with pytest.raises(checkout.CheckoutError, match="remove it"):
        checkout.verify(tmp_path / "cache", pin)


def test_a_directory_that_is_no_checkout_must_be_removed(
    tmp_path: Path, pin: checkout.Pin
) -> None:
    """Fetching again cannot repair it, and it is not deleted for the user."""
    path = tmp_path / "cache" / pin.commit
    path.mkdir(parents=True)
    (path / "keep").write_text("mine\n")

    with pytest.raises(checkout.CheckoutError, match="remove it"):
        checkout.install(tmp_path / "cache", pin)

    assert (path / "keep").exists(), "nothing may be deleted"


def test_the_callers_repository_variables_are_ignored(
    tmp_path: Path, pin: checkout.Pin, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exported ``GIT_DIR`` must not redirect the fetch or the checkout."""
    caller = tmp_path / "caller"
    caller.mkdir()
    _git(caller, "init", "--quiet")
    head = _commit(caller, "caller\n")
    branch = _git(caller, "symbolic-ref", "HEAD")
    with monkeypatch.context() as patched:
        patched.setenv("GIT_DIR", str(caller / ".git"))
        patched.setenv("GIT_WORK_TREE", str(caller))
        patched.setenv("GIT_INDEX_FILE", str(caller / ".git/index"))

        path = checkout.install(tmp_path / "cache", pin)

    assert _git(caller, "symbolic-ref", "HEAD") == branch, "HEAD was detached"
    assert _git(caller, "rev-parse", "HEAD") == head, "HEAD moved"
    assert (path / "file").read_text() == "pinned\n", "wrong checkout"


@pytest.mark.parametrize("repository", ["upstream", "gone"])
def test_the_command_line_reports_its_outcome(
    tmp_path: Path, pin: checkout.Pin, repository: str
) -> None:
    """Success prints the path; a ``CheckoutError`` exits with status 1."""
    manifest = tmp_path / "pin.toml"
    manifest.write_text(
        f'repository = "{tmp_path / repository}"\ncommit = "{pin.commit}"\n'
    )
    command = ["uv", "run", "--script", str(REPO_ROOT / "scripts/df12_ansible_cli.py")]
    command += ["install", "--pin", str(manifest), "--home", str(tmp_path / "cache")]

    result = subprocess.run(
        command, check=False, capture_output=True, text=True, timeout=600
    )

    if repository == "upstream":
        assert result.returncode == 0, result.stderr
        assert str(tmp_path / "cache" / pin.commit) in result.stdout, result.stdout
    else:
        assert result.returncode == 1, result.stdout
        assert result.stderr.startswith("df12-ansible: error:"), result.stderr
