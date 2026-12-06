"""Property tests for the install-skills catalogue update policy.

An existing catalogue checkout may hold a user's work, so `install-skills`
refuses a checkout with tracked changes or with commits that are neither on the
remote default branch nor the tip of a currently advertised branch. It must
also follow the default branch the remote advertises now, not a cached
`origin/HEAD`. Those decisions combine a dirty tree, local commits, published
and deleted remote branches, and a changed remote default, so the named
examples in `tests/test_install_skills.py` sample only part of the state space.

These properties generate the state against real Git fixtures routed through
the installer's own URL rewrite, then assert the whole contract: a refused
update changes nothing, and an accepted update lands on the advertised default.
Every generated example builds its own HOME and fixture tree, so no state
survives between examples.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from test_install_skills import (
    build_installer_environment,
    run_git,
    run_installer_in,
)

pytestmark = pytest.mark.slow

#: Every generated repository state.
SCENARIO = st.sampled_from(
    [
        "pristine",
        "tracked-change",
        "local-commit",
        "published-commit",
        "stale-tracking-ref",
    ]
)

#: The branch a fixture remote may advertise as its default.
REMOTE_DEFAULT = st.sampled_from(["main", "next"])

#: Whether the clone starts on the remote default or on another branch.
CLONE_BRANCH = st.sampled_from(["default", "other"])

STATE = st.tuples(SCENARIO, REMOTE_DEFAULT, CLONE_BRANCH)


def _git(env: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run git in the fixture environment.

    Parameters
    ----------
    env : dict of str to str
        Process environment that disables system and global Git configuration.
    arguments : str
        Git arguments, including `-C` and a path where one is needed.

    Returns
    -------
    subprocess.CompletedProcess
        Completed git process with its exit code, stdout and stderr.
    """
    return run_git(env, *arguments)


def _rev(env: dict[str, str], repo: Path, revision: str) -> str:
    """Return a revision's object name.

    Parameters
    ----------
    env : dict of str to str
        Process environment that disables system and global Git configuration.
    repo : Path
        Repository to query.
    revision : str
        Revision expression to resolve.

    Returns
    -------
    str
        Full object name of the resolved revision.
    """
    return _git(env, "-C", str(repo), "rev-parse", revision).stdout.strip()


def _append(path: Path, text: str) -> None:
    """Append a line to a tracked file.

    Parameters
    ----------
    path : Path
        File to append to.
    text : str
        Line to append.
    """
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")


def _commit(env: dict[str, str], repo: Path, message: str) -> None:
    """Commit every change in a repository.

    Parameters
    ----------
    env : dict of str to str
        Process environment that disables system and global Git configuration.
    repo : Path
        Repository to commit in.
    message : str
        Commit subject.
    """
    _git(env, "-C", str(repo), "add", "--all")
    _git(
        env,
        "-C", str(repo),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "-m", message,
    )


def _prepare_remote(
    fixture: Path, env: dict[str, str], default_branch: str
) -> str:
    """Give the fixture remote its advertised default branch.

    Parameters
    ----------
    fixture : Path
        Local Git repository the fake `git` serves as the remote.
    env : dict of str to str
        Process environment that disables system and global Git configuration.
    default_branch : str
        Branch the remote advertises as its default.

    Returns
    -------
    str
        Object name of the advertised default branch tip.
    """
    if default_branch != "main":
        _git(env, "-C", str(fixture), "checkout", "--quiet", "-b", default_branch)
    _append(fixture / "skills" / "rust-router" / "SKILL.md", "remote tip\n")
    _commit(env, fixture, "remote tip")
    return _rev(env, fixture, "HEAD")


def _apply_scenario(
    scenario: str, fixture: Path, checkout: Path, env: dict[str, str]
) -> bool:
    """Build one generated repository state.

    Parameters
    ----------
    scenario : str
        Named state to construct.
    fixture : Path
        Local Git repository the fake `git` serves as the remote.
    checkout : Path
        Existing catalogue checkout.
    env : dict of str to str
        Process environment that disables system and global Git configuration.

    Returns
    -------
    bool
        Whether the state is safe, so the installer must update the checkout.
    """
    if scenario == "pristine":
        return True
    if scenario == "tracked-change":
        _append(checkout / "skills" / "rust-router" / "SKILL.md", "edit\n")
        return False
    if scenario == "local-commit":
        _git(env, "-C", str(checkout), "checkout", "--quiet", "-B", "work")
        _append(checkout / "skills" / "rust-router" / "SKILL.md", "work\n")
        _commit(env, checkout, "local work")
        return False
    if scenario == "published-commit":
        # The remote cannot name a commit it has never seen, so publish the
        # work by pushing the clone's branch to the fixture remote.
        _git(env, "-C", str(checkout), "checkout", "--quiet", "-B", "work")
        _append(checkout / "skills" / "rust-router" / "SKILL.md", "work\n")
        _commit(env, checkout, "local work")
        _git(env, "-C", str(checkout), "push", "--quiet", "origin", "work")
        return True
    if scenario == "stale-tracking-ref":
        # A branch deleted on the remote leaves its tracking ref behind. It is
        # not proof of publication, but a safe update must not drop it.
        _git(env, "-C", str(checkout), "checkout", "--quiet", "-B", "gone")
        _append(checkout / "skills" / "rust-router" / "SKILL.md", "gone\n")
        _commit(env, checkout, "gone work")
        _git(
            env, "-C", str(checkout), "update-ref",
            "refs/remotes/origin/gone", _rev(env, checkout, "HEAD"),
        )
        _git(
            env, "-C", str(checkout), "checkout", "--quiet", "-B", "main",
            _rev(env, checkout, "refs/remotes/origin/main"),
        )
        return True
    raise AssertionError(f"unknown scenario {scenario!r}")


# `tmp_path` is function-scoped, but each generated example creates a fresh
# UUID-named directory beneath it and builds its own HOME and Git fixtures
# there, so no fixture state carries across examples. The suppression records
# that deliberate isolation rather than relying on the unstable default.
@settings(
    max_examples=24,
    deadline=None,
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.function_scoped_fixture,
    ],
)
@given(STATE)
def test_the_update_policy_never_discards_work_and_follows_the_default(
    tmp_path: Path, state: tuple[str, str, str]
) -> None:
    """Refusal preserves the checkout; acceptance lands on the default branch."""
    scenario, default_branch, clone_branch = state
    root = tmp_path / uuid.uuid4().hex
    root.mkdir()
    env = build_installer_environment(root)
    fixture = root / "fixtures" / "rust-skill"
    default_tip = _prepare_remote(fixture, env, default_branch)
    home = root / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    _git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    if default_branch != "main":
        _git(
            env, "-C", str(checkout), "checkout", "--quiet",
            "refs/remotes/origin/main",
        )
    if clone_branch == "other":
        _git(
            env, "-C", str(checkout), "checkout", "--quiet", "-B", "other",
            default_tip,
        )
    expected_safe = _apply_scenario(scenario, fixture, checkout, env)
    head_before = _rev(env, checkout, "HEAD")
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    text_before = skill.read_text(encoding="utf-8")
    stale_ref_before = (
        _rev(env, checkout, "refs/remotes/origin/gone")
        if scenario == "stale-tracking-ref"
        else None
    )

    result = run_installer_in(home, env)

    label = f"{scenario}/{default_branch}/{clone_branch}"
    if not expected_safe:
        assert result.returncode != 0, (
            f"{label}: unsafe state accepted; stdout={result.stdout!r}"
        )
        assert _rev(env, checkout, "HEAD") == head_before, (
            f"{label}: refusal moved the checkout"
        )
        assert skill.read_text(encoding="utf-8") == text_before, (
            f"{label}: refusal changed the checkout work"
        )
        return

    assert result.returncode == 0, (
        f"{label}: safe state refused; stderr={result.stderr!r}"
    )
    branch = _git(
        env, "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"
    ).stdout.strip()
    assert branch == default_branch, (
        f"{label}: expected the advertised default {default_branch!r}, "
        f"got {branch!r}"
    )
    if stale_ref_before is not None:
        assert _rev(env, checkout, "refs/remotes/origin/gone") == stale_ref_before, (
            f"{label}: the stale tracking ref must survive a safe update"
        )
    installed = home / ".codex" / "skills" / "rust-router" / "SKILL.md"
    assert "remote tip" in installed.read_text(encoding="utf-8"), (
        f"{label}: installed content must come from the advertised default"
    )
