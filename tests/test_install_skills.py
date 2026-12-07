"""Behavioural tests for the install-skills installer orchestration.

`install-skills` must install the nextest and vidai-mock skills from the
managed `agent-helper-scripts` checkout. The retired standalone
`nextest-skill` and `vidai-mock-skill` repositories are no longer contacted,
so an implementation that restored their clone or copy calls would break the
skills' provenance without failing any narrower test:
`tests/test_comenq_coderabbit_install.py` extracts and exercises `copy_skills`
alone and deliberately never runs the installer's orchestration.

These tests run the real script as a subprocess with a fake `git` first on
PATH, a temporary HOME, and the real `fd` binary. The fake `git` never touches
the network; it records its argv and creates plausible checkouts so
`copy_skills` has real directories to copy. HOME and FD_BIN keep every side
effect inside `tmp_path`, so the real skill directories are never touched.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_SKILLS_PATH = REPO_ROOT / "install-skills"
BASH_PATH = Path(shutil.which("bash") or "/usr/bin/bash")

HELPER_REPO_URL = "https://github.com/leynos/agent-helper-scripts.git"
CATALOGUE_SKILLS = {
    "rust-skill": ("rust-router",),
    "python-skill": ("python-router",),
    "rescript-skill": ("rescript-router",),
    "typescript-skill": (
        "typescript-router", "biome-typescript", "fast-check",
        "lemmascript", "zod4-typescript",
    ),
}
REPOSITORIES = ("agent-helper-scripts", *CATALOGUE_SKILLS)

#: Skill directories the managed checkout must deliver to both agents.
MANAGED_SKILLS = ("nextest", "vidai-mock")

#: Directories of the retired standalone repositories, whose skills are now
#: imported into the managed checkout.
RETIRED_REPO_DIRS = ("nextest-skill", "vidai-mock-skill")

#: Marker written into a stale standalone checkout; it must never reach an
#: installed skill path.
STALE_SENTINEL = "stale-standalone-checkout-sentinel"

#: Fake `git` body: log the argv, then create a checkout for clone calls.
#: Every non-clone call (fetch, reset, sparse-checkout) succeeds without
#: touching the network, as the real commands would for an existing checkout.
FAKE_GIT_BODY = """\
printf 'git %s\\n' "$*" >> "${GIT_LOG:?}"

if [[ "${1:-}" != clone ]]; then
  exit 0
fi

repo_url=""
for argument in "$@"; do
  if [[ "${argument}" == *://* ]]; then
    repo_url="${argument}"
  fi
done
checkout_dir="${!#}"

mkdir -p "${checkout_dir}/.git"
case "${repo_url}" in
  *agent-helper-scripts*)
    cp -a "${FAKE_GIT_FIXTURES:?}/agent-helper-scripts/skills" "${checkout_dir}/"
    ;;
  *rust-skill*|*python-skill*|*rescript-skill*|*typescript-skill*)
    repo=${repo_url##*/}
    cp -a "${FAKE_GIT_FIXTURES:?}/${repo%.git}/skills" "${checkout_dir}/"
    ;;
  *)
    cp -a "${FAKE_GIT_FIXTURES:?}/standalone/skills" "${checkout_dir}/"
    ;;
esac
"""


def _fd_binary() -> str:
    """Return the file-finder binary the installer requires.

    Returns
    -------
    str
        An absolute path to `fd`, or to `fdfind` on Debian-derived systems.

    Raises
    ------
    pytest.skip.Exception
        Raised when neither binary is installed, because the installer itself
        refuses to run without one.
    """
    found = shutil.which("fd") or shutil.which("fdfind")
    if found is None:
        pytest.skip("install-skills requires fd or fdfind, which is not installed")
    return found


def installer_home_relative_repo_dir() -> Path:
    """Return the managed checkout path the installer derives from HOME.

    Returns
    -------
    Path
        The HOME-relative default of `REPO_DIR`, such as
        `git/agent-helper-scripts`.

    Raises
    ------
    AssertionError
        Raised when the installer no longer derives `REPO_DIR` from HOME, so
        an install could escape the temporary HOME under test.
    """
    pattern = re.compile(
        r'^REPO_DIR="\$\{REPO_DIR:-\$\{HELPER_TOOLS_REPO_DIR:-\$\{HOME\}'
        r'(?P<relative>[^"]*)\}\}"$',
        re.MULTILINE,
    )
    match = pattern.search(INSTALL_SKILLS_PATH.read_text(encoding="utf-8"))
    assert match is not None, (
        "install-skills must keep deriving REPO_DIR from HOME, so the managed "
        "checkout under test stays inside the temporary HOME"
    )
    return Path(match.group("relative").lstrip("/"))


def agent_skill_dirs(home: Path) -> tuple[tuple[Path, str], ...]:
    """Return each agent's installed skill root and its display name.

    Parameters
    ----------
    home : Path
        Temporary HOME the installer writes its skill directories under.

    Returns
    -------
    tuple of tuple of (Path, str)
        One entry per agent, pairing the skill root with its display name.
    """
    return (
        (home / ".codex" / "skills", "Codex"),
        (home / ".claude" / "skills", "Claude"),
    )


def write_script(path: Path, body: str) -> None:
    """Write an executable Bash helper script.

    Parameters
    ----------
    path : Path
        Destination script path; its parent directory must exist.
    body : str
        Script body appended after the shebang and safety options.

    Returns
    -------
    None
        The function writes the file in place.

    Raises
    ------
    OSError
        Raised when the file cannot be written or chmod fails.
    """
    path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n")
    path.chmod(0o755)


def build_fixtures(fixtures: Path) -> None:
    """Populate the checkout contents the fake `git` creates.

    Parameters
    ----------
    fixtures : Path
        Directory that receives one tree per repository the fake `git` can be
        asked to clone. The managed checkout carries nextest and vidai-mock,
        the language catalogues carry distinguishable skills,
        and the standalone tree carries the sentinel content a stale
        standalone checkout would hold.

    Returns
    -------
    None
        Trees are written in place.

    Raises
    ------
    OSError
        Raised when a fixture file cannot be written.
    """
    helper_skills = fixtures / "agent-helper-scripts" / "skills"
    for skill in MANAGED_SKILLS:
        skill_dir = helper_skills / skill
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {skill}\n---\n"
            f"agent-helper-scripts checkout copy of {skill}\n",
            encoding="utf-8",
        )
    for repository, names in CATALOGUE_SKILLS.items():
        for name in names:
            skill = fixtures / repository / "skills" / name
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                f"---\nname: {name}\n---\n{repository} checkout copy\n",
                encoding="utf-8",
            )
    standalone_skills = fixtures / "standalone" / "skills"
    for skill in MANAGED_SKILLS:
        skill_dir = standalone_skills / skill
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"{STALE_SENTINEL}\n",
            encoding="utf-8",
        )


def run_installer(
    tmp_path: Path,
    home: Path,
    *,
    git_log: Path,
) -> subprocess.CompletedProcess[str]:
    """Run the real installer against a temporary HOME and a fake `git`.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory that holds the fake `git` and its fixtures.
    home : Path
        Temporary HOME the installer derives every path from.
    git_log : Path
        File the fake `git` appends its argv to.

    Returns
    -------
    subprocess.CompletedProcess
        Completed Bash process with its exit code, stdout and stderr.

    Raises
    ------
    OSError
        Raised when the Bash process cannot be started.

    Notes
    -----
    The environment is built from scratch so an ambient REPO_DIR,
    HELPER_TOOLS_REPO_DIR or HELPER_TOOLS_REPO_BRANCH cannot redirect the
    installer outside the temporary HOME.
    """
    bin_dir = tmp_path / "bin"
    fixtures = tmp_path / "fixtures"
    bin_dir.mkdir(parents=True)
    build_fixtures(fixtures)
    write_script(bin_dir / "git", FAKE_GIT_BODY)
    home.mkdir(parents=True, exist_ok=True)
    process_env = {
        "HOME": home.as_posix(),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FD_BIN": _fd_binary(),
        "FAKE_GIT_FIXTURES": fixtures.as_posix(),
        "GIT_LOG": git_log.as_posix(),
    }
    return subprocess.run(
        [str(BASH_PATH), "--norc", "--noprofile", str(INSTALL_SKILLS_PATH)],
        cwd=home,
        env=process_env,
        text=True,
        capture_output=True,
        check=False,
    )


def run_installer_in(
    home: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run the real installer with a prepared environment and HOME.

    Parameters
    ----------
    home : Path
        Temporary HOME the installer derives every path from.
    env : dict of str to str
        Fully prepared process environment, including the fake or real `git`.

    Returns
    -------
    subprocess.CompletedProcess
        Completed Bash process with its exit code, stdout and stderr.
    """
    return subprocess.run(
        [str(BASH_PATH), "--norc", "--noprofile", str(INSTALL_SKILLS_PATH)],
        cwd=home,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def run_git(
    env: dict[str, str], *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run git with a prepared environment and capture its output.

    Parameters
    ----------
    env : dict of str to str
        Process environment that routes managed URLs to local fixtures.
    arguments : str
        Git arguments, including `-C` and a path where the command needs one.
    check : bool
        Whether a non-zero exit raises `subprocess.CalledProcessError`.

    Returns
    -------
    subprocess.CompletedProcess
        Completed git process with its exit code, stdout and stderr.
    """
    return subprocess.run(
        ["git", *arguments],
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def test_installer_contacts_only_the_managed_repositories(tmp_path: Path) -> None:
    """The installer clones each managed source exactly once."""
    home = tmp_path / "home"
    git_log = tmp_path / "git.log"

    result = run_installer(tmp_path, home, git_log=git_log)

    assert result.returncode == 0, (
        "install-skills must succeed with a fake git on PATH: "
        f"expected exit 0 but got {result.returncode}; stderr={result.stderr!r}"
    )
    lines = git_log.read_text(encoding="utf-8").splitlines()
    clone_lines = [line for line in lines if line.startswith("git clone")]
    clone_urls = [
        argument for line in clone_lines for argument in line.split()
        if argument.startswith("https://")
    ]
    assert clone_urls == [
        f"https://github.com/leynos/{repository}.git" for repository in REPOSITORIES
    ]
    retired_lines = [
        line for line in lines if any(name in line for name in RETIRED_REPO_DIRS)
    ]
    assert retired_lines == [], (
        "install-skills must not clone, fetch, or reset the retired standalone "
        f"repositories nextest-skill and vidai-mock-skill: {retired_lines!r}"
    )


def build_installer_environment(root: Path) -> dict[str, str]:
    """Build committed Git fixtures and the environment that routes to them.

    Parameters
    ----------
    root : Path
        Directory that receives `home/`, `fixtures/` and `bin/`.

    Returns
    -------
    dict of str to str
        Process environment whose `git` wrapper routes every managed URL to a
        local fixture repository and whose HOME is `root/home`.
    """
    home = root / "home"
    home.mkdir()
    fixtures = root / "fixtures"
    build_fixtures(fixtures)
    agents = fixtures / "agent-helper-scripts" / "agents"
    agents.mkdir()
    shutil.copyfile(REPO_ROOT / "agents" / "subagents.yml", agents / "subagents.yml")
    process_env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "file",
        "FD_BIN": _fd_binary(),
    }
    for repository in REPOSITORIES:
        source = fixtures / repository
        commands = (
            ("init", "--initial-branch=main"),
            ("add", "."),
            (
                "-c", "user.name=Test User", "-c",
                "user.email=test@example.invalid", "commit", "-m", "fixture",
            ),
        )
        for command in commands:
            subprocess.run(
                ["/usr/bin/git", "-C", str(source), *command],
                env=process_env,
                check=True,
                capture_output=True,
                text=True,
            )
    typescript = fixtures / "typescript-skill"
    shutil.rmtree(typescript / "skills" / "zod4-typescript")
    for command in (
        ("checkout", "--quiet", "-b", "initial-skill"),
        ("add", "--all"),
        (
            "-c", "user.name=Test User", "-c",
            "user.email=test@example.invalid", "commit", "--quiet", "-m",
            "initial-skill fixture",
        ),
        ("checkout", "--quiet", "main"),
    ):
        subprocess.run(
            ["/usr/bin/git", "-C", str(typescript), *command],
            env=process_env,
            check=True,
            capture_output=True,
            text=True,
        )
    bin_dir = root / "bin"
    bin_dir.mkdir()
    routing = " ".join(
        f"-c {shlex.quote(f'url.{(fixtures / repository).as_uri()}.insteadOf={url}')}"
        for repository in REPOSITORIES
        for url in (f"https://github.com/leynos/{repository}.git",)
    )
    write_script(bin_dir / "git", f'exec /usr/bin/git {routing} "$@"')
    process_env["PATH"] = f"{bin_dir}:/usr/bin:/bin"
    return process_env


@pytest.fixture
def local_installer_repositories(tmp_path: Path) -> dict[str, str]:
    """Route managed repository URLs to committed local Git fixture trees."""
    return build_installer_environment(tmp_path)


@pytest.mark.parametrize("existing_checkout", [False, True], ids=["fresh", "skills-only"])
def test_installer_retains_effective_agent_manifest(
    tmp_path: Path,
    local_installer_repositories: dict[str, str],
    existing_checkout: bool,
) -> None:
    """Fresh installation and skills-only updates retain the helper manifest."""
    home = tmp_path / "home"
    checkout = home / installer_home_relative_repo_dir()
    manifest = checkout / "agents" / "subagents.yml"
    if existing_checkout:
        checkout.parent.mkdir(parents=True)
        for arguments in (
            ("clone", "--sparse", HELPER_REPO_URL, str(checkout)),
            ("-C", str(checkout), "sparse-checkout", "set", "skills"),
        ):
            subprocess.run(
                ["git", *arguments],
                env=local_installer_repositories,
                check=True,
                capture_output=True,
                text=True,
            )
        assert not manifest.exists(), "the update must start with a skills-only checkout"

    result = subprocess.run(
        [str(BASH_PATH), "--norc", "--noprofile", str(INSTALL_SKILLS_PATH)],
        cwd=home,
        env=local_installer_repositories,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert manifest.is_file(), "installed workflows must be able to read agents/subagents.yml"
    assert manifest.read_bytes() == (REPO_ROOT / "agents" / "subagents.yml").read_bytes(), (
        "the retained manifest must match the managed helper source"
    )
    for skills_dir, _agent in agent_skill_dirs(home):
        for skill in MANAGED_SKILLS:
            assert (skills_dir / skill / "SKILL.md").read_bytes() == (
                checkout / "skills" / skill / "SKILL.md"
            ).read_bytes(), f"installed {skill} must match the retained helper checkout"


def test_installer_delivers_both_imported_skills_from_the_managed_checkout(
    tmp_path: Path,
) -> None:
    """nextest and vidai-mock reach both agents from the managed checkout."""
    home = tmp_path / "home"

    result = run_installer(tmp_path, home, git_log=tmp_path / "git.log")

    assert result.returncode == 0, (
        "install-skills must succeed with a fake git on PATH: "
        f"expected exit 0 but got {result.returncode}; stderr={result.stderr!r}"
    )
    managed_skills = home / installer_home_relative_repo_dir() / "skills"
    for skills_dir, agent in agent_skill_dirs(home):
        for skill in MANAGED_SKILLS:
            expected = managed_skills / skill / "SKILL.md"
            installed = skills_dir / skill / "SKILL.md"
            assert installed.is_file(), (
                f"the installer must copy {skill} into the {agent} skill path: "
                f"expected a file at {installed}"
            )
            assert installed.read_bytes() == expected.read_bytes(), (
                f"the {agent} install of {skill} must match the managed "
                f"checkout's own copy at {expected}"
            )


def test_stale_standalone_checkout_cannot_supply_the_installed_skills(
    tmp_path: Path,
) -> None:
    """Stale standalone checkouts are ignored: managed content wins."""
    home = tmp_path / "home"
    repo_parent = installer_home_relative_repo_dir().parent
    for repo_dir, skill in zip(RETIRED_REPO_DIRS, MANAGED_SKILLS, strict=True):
        stale_skill = home / repo_parent / repo_dir / "skills" / skill
        stale_skill.mkdir(parents=True)
        (stale_skill / "SKILL.md").write_text(
            f"{STALE_SENTINEL}\n",
            encoding="utf-8",
        )

    result = run_installer(tmp_path, home, git_log=tmp_path / "git.log")

    assert result.returncode == 0, (
        "install-skills must succeed with stale standalone checkouts on disk: "
        f"expected exit 0 but got {result.returncode}; stderr={result.stderr!r}"
    )
    for skills_dir, agent in agent_skill_dirs(home):
        for skill in MANAGED_SKILLS:
            installed = skills_dir / skill / "SKILL.md"
            assert installed.is_file(), (
                f"the installer must copy {skill} into the {agent} skill path: "
                f"expected a file at {installed}"
            )
            assert STALE_SENTINEL not in installed.read_text(encoding="utf-8"), (
                f"the {agent} install of {skill} must come from the managed "
                f"checkout, not a stale standalone one: {installed}"
            )
        stale_copies = sorted(
            path
            for path in skills_dir.rglob("*.md")
            if STALE_SENTINEL in path.read_text(encoding="utf-8")
        )
        assert stale_copies == [], (
            f"no stale standalone content may be installed into the {agent} "
            f"skill path: found it in {stale_copies!r}"
        )


def test_installer_reports_a_managed_checkout_without_a_skills_directory(
    tmp_path: Path,
) -> None:
    """A checkout missing its skills directory fails loudly, naming the path."""
    home = tmp_path / "home"
    managed_checkout = home / installer_home_relative_repo_dir()
    managed_checkout.mkdir(parents=True)

    result = run_installer(tmp_path, home, git_log=tmp_path / "git.log")

    assert result.returncode != 0, (
        "install-skills must fail when the managed checkout has no skills "
        f"directory: expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert "Skills directory not found" in result.stderr, (
        "install-skills must report the missing skills directory on stderr: "
        f"got {result.stderr!r}"
    )
    missing = managed_checkout / "skills"
    assert str(missing) in result.stderr, (
        f"install-skills must name the missing directory {missing}: "
        f"got {result.stderr!r}"
    )


@pytest.mark.parametrize("shared_skills_present", [False, True])
def test_installer_copies_language_catalogues_to_both_agents(
    tmp_path: Path, shared_skills_present: bool
) -> None:
    """Each catalogue supplies its own skills to Claude and the selected root."""
    home = tmp_path / "home"
    shared_skills = home / ".agents" / "skills"
    codex_skills = home / ".codex" / "skills"
    if shared_skills_present:
        shared_skills.mkdir(parents=True)
        codex_skills.mkdir(parents=True)

    result = run_installer(tmp_path, home, git_log=tmp_path / "git.log")

    assert result.returncode == 0, result.stderr
    selected_root = shared_skills if shared_skills_present else codex_skills
    destinations = (selected_root, home / ".claude" / "skills")
    for catalogue, skills in CATALOGUE_SKILLS.items():
        for skill in skills:
            source = home / "git" / catalogue / "skills" / skill / "SKILL.md"
            for destination in destinations:
                installed = destination / skill / "SKILL.md"
                assert installed.read_bytes() == source.read_bytes()
    if shared_skills_present:
        assert not list(codex_skills.iterdir())


def test_installer_updates_a_single_branch_catalogue_checkout(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A checkout without origin/HEAD moves to the catalogue default branch."""
    home = tmp_path / "home"
    checkout = home / "git" / "typescript-skill"
    checkout.parent.mkdir(parents=True)
    subprocess.run(
        [
            "git", "clone", "--quiet", "--depth", "1", "--single-branch",
            "--branch", "initial-skill",
            "https://github.com/leynos/typescript-skill.git", str(checkout),
        ],
        env=local_installer_repositories,
        check=True,
        capture_output=True,
        text=True,
    )
    origin_head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--verify", "origin/HEAD"],
        env=local_installer_repositories,
        capture_output=True,
        text=True,
    )
    assert origin_head.returncode != 0, "the fixture must start without origin/HEAD"
    assert not (checkout / "skills" / "zod4-typescript").exists(), (
        "the initial-skill fixture must not carry the skill main adds"
    )

    result = run_installer_in(home, local_installer_repositories)

    assert result.returncode == 0, result.stderr
    branch = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"],
        env=local_installer_repositories,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert branch == "main", (
        f"install-skills must move the checkout to the default branch: got {branch!r}"
    )
    installed = home / ".codex" / "skills" / "zod4-typescript" / "SKILL.md"
    source = checkout / "skills" / "zod4-typescript" / "SKILL.md"
    assert installed.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("damage", ["tracked-change", "local-commit"])
def test_installer_refuses_to_discard_catalogue_checkout_work(
    tmp_path: Path,
    local_installer_repositories: dict[str, str],
    damage: str,
) -> None:
    """A modified or unpublished catalogue checkout is reported, not reset."""
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "clone", "--quiet", "https://github.com/leynos/rust-skill.git",
         str(checkout)],
        env=local_installer_repositories,
        check=True,
        capture_output=True,
        text=True,
    )
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    edited = skill.read_text(encoding="utf-8") + "local work\n"
    skill.write_text(edited, encoding="utf-8")
    if damage == "local-commit":
        subprocess.run(
            [
                "git", "-C", str(checkout), "-c", "user.name=Test User",
                "-c", "user.email=test@example.invalid", "commit", "--quiet",
                "--all", "-m", "local work",
            ],
            env=local_installer_repositories,
            check=True,
            capture_output=True,
            text=True,
        )

    result = run_installer_in(home, local_installer_repositories)

    assert result.returncode != 0, (
        "install-skills must refuse to discard catalogue work: "
        f"expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert str(checkout) in result.stderr, (
        f"install-skills must name the unsafe checkout {checkout}: "
        f"got {result.stderr!r}"
    )
    if damage == "tracked-change":
        assert "uncommitted changes" in result.stderr, result.stderr
    else:
        assert "not on the remote" in result.stderr, result.stderr
        assert "tip of a current remote branch" in result.stderr, result.stderr
        subject = subprocess.run(
            ["git", "-C", str(checkout), "log", "-1", "--format=%s"],
            env=local_installer_repositories,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        assert subject == "local work"
    assert skill.read_text(encoding="utf-8") == edited, (
        "install-skills must leave the local work in place"
    )
    assert not (home / ".codex" / "skills" / "rust-router").exists(), (
        "install-skills must not copy any skill after refusing a catalogue update"
    )


def test_installer_refuses_a_checkout_whose_remote_branch_was_deleted(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A stale remote-tracking ref is not proof that work is published."""
    fixture = tmp_path / "fixtures" / "rust-skill"
    env = local_installer_repositories
    run_git(env, "-C", str(fixture), "checkout", "--quiet", "-b", "retired")
    marker = fixture / "skills" / "rust-router" / "retired.txt"
    marker.write_text("retired work\n", encoding="utf-8")
    run_git(env, "-C", str(fixture), "add", "--all")
    run_git(
        env,
        "-C", str(fixture),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "-m", "retired work",
    )
    run_git(env, "-C", str(fixture), "checkout", "--quiet", "main")

    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    run_git(env, "-C", str(checkout), "checkout", "--quiet", "retired")
    head_before = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()
    run_git(env, "-C", str(fixture), "branch", "--quiet", "-D", "retired")
    stale_refs = run_git(
        env, "-C", str(checkout), "branch", "--remotes", "--contains", head_before
    ).stdout
    assert "origin/retired" in stale_refs, (
        "the fixture must leave a stale remote-tracking ref after the branch is gone"
    )

    result = run_installer_in(home, env)

    assert result.returncode != 0, (
        "install-skills must not treat a stale remote-tracking ref as published: "
        f"expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert str(checkout) in result.stderr, result.stderr
    assert "tip of a current remote branch" in result.stderr, result.stderr
    head_after = run_git(env, "-C", str(checkout), "rev-parse", "HEAD").stdout
    assert head_after.strip() == head_before, (
        "install-skills must leave the checkout work intact"
    )
    work = checkout / "skills" / "rust-router" / "retired.txt"
    assert work.read_text(encoding="utf-8") == "retired work\n"
    assert not (home / ".codex" / "skills" / "rust-router").exists()


def test_installer_follows_the_current_remote_default_branch(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A stale local origin/HEAD does not pin the catalogue update."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    origin_head = run_git(
        env, "-C", str(checkout), "symbolic-ref", "refs/remotes/origin/HEAD"
    ).stdout.strip()
    assert origin_head == "refs/remotes/origin/main", (
        "the fixture must start with a local origin/HEAD on main"
    )

    fixture = tmp_path / "fixtures" / "rust-skill"
    run_git(env, "-C", str(fixture), "checkout", "--quiet", "-b", "next")
    source = fixture / "skills" / "rust-router" / "SKILL.md"
    source.write_text(
        source.read_text(encoding="utf-8") + "next default\n", encoding="utf-8"
    )
    run_git(env, "-C", str(fixture), "add", "--all")
    run_git(
        env,
        "-C", str(fixture),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "-m", "next default",
    )

    result = run_installer_in(home, env)

    assert result.returncode == 0, result.stderr
    branch = run_git(
        env, "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"
    ).stdout.strip()
    assert branch == "next", (
        "install-skills must follow the remote's current default branch: "
        f"got {branch!r}"
    )
    installed = home / ".codex" / "skills" / "rust-router" / "SKILL.md"
    assert "next default" in installed.read_text(encoding="utf-8")
    assert installed.read_bytes() == (
        checkout / "skills" / "rust-router" / "SKILL.md"
    ).read_bytes()


def test_installer_preserves_a_tracking_ref_when_it_refuses_a_rewritten_default(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A refused update must not rewrite the clone's origin/main."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    tracking_before = run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/main"
    ).stdout.strip()
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    skill.write_text(
        skill.read_text(encoding="utf-8") + "local work\n", encoding="utf-8"
    )
    run_git(
        env,
        "-C", str(checkout),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "--all", "-m", "local work",
    )
    head_before = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()
    fixture = tmp_path / "fixtures" / "rust-skill"
    run_git(
        env,
        "-C", str(fixture),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "--amend", "-m", "rewritten fixture",
    )
    rewritten = run_git(
        env, "-C", str(fixture), "rev-parse", "HEAD"
    ).stdout.strip()
    assert rewritten != tracking_before, "the fixture must rewrite its default branch"

    result = run_installer_in(home, env)

    assert result.returncode != 0, (
        "install-skills must refuse the unpublished local commit: "
        f"expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert "tip of a current remote branch" in result.stderr, result.stderr
    tracking_after = run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/main"
    ).stdout.strip()
    assert tracking_after == tracking_before, (
        "a refused update must leave the existing tracking ref intact"
    )
    head_after = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()
    assert head_after == head_before, "install-skills must leave the local commit in place"
    assert not (home / ".codex" / "skills" / "rust-router").exists()


def test_installer_accepts_a_commit_at_a_live_remote_branch_tip(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A commit published on a live non-default branch authorizes the move."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    run_git(env, "-C", str(checkout), "checkout", "--quiet", "-B", "side")
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    skill.write_text(
        skill.read_text(encoding="utf-8") + "side work\n", encoding="utf-8"
    )
    run_git(env, "-C", str(checkout), "add", "--all")
    run_git(
        env,
        "-C", str(checkout),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "-m", "side work",
    )
    run_git(env, "-C", str(checkout), "push", "--quiet", "origin", "side")
    tip = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()

    result = run_installer_in(home, env)

    assert result.returncode == 0, result.stderr
    branch = run_git(
        env, "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"
    ).stdout.strip()
    assert branch == "main", (
        f"install-skills must move the checkout to the default: got {branch!r}"
    )
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/side"
    ).stdout.strip() == tip, "the live branch tip must remain reachable"
    installed = home / ".codex" / "skills" / "rust-router" / "SKILL.md"
    assert installed.read_bytes() == (
        checkout / "skills" / "rust-router" / "SKILL.md"
    ).read_bytes(), "the install must come from the default branch, not the side branch"


def test_installer_keeps_a_stale_tracking_ref_that_retains_an_old_commit(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A safe update must not drop the only ref retaining an old commit."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    old = run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/main"
    ).stdout.strip()
    fixture = tmp_path / "fixtures" / "rust-skill"
    marker = fixture / "skills" / "rust-router" / "SKILL.md"
    marker.write_text(
        marker.read_text(encoding="utf-8") + "rewritten default\n",
        encoding="utf-8",
    )
    run_git(env, "-C", str(fixture), "add", "--all")
    # Amend the root commit so the rewritten default is unrelated to the old
    # tip; only the stale origin/main ref then retains the old commit.
    run_git(
        env,
        "-C", str(fixture),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "--amend", "-m", "rewritten default",
    )
    new = run_git(env, "-C", str(fixture), "rev-parse", "HEAD").stdout.strip()
    assert new != old, "the fixture must rewrite its default branch"
    run_git(
        env, "-C", str(checkout), "fetch", "--quiet", "--refmap=", "origin", "main"
    )
    run_git(
        env, "-C", str(checkout), "checkout", "--quiet", "-B", "main", "FETCH_HEAD"
    )
    ancestor = run_git(
        env,
        "-C", str(checkout),
        "merge-base", "--is-ancestor", old, "HEAD",
        check=False,
    )
    assert ancestor.returncode != 0, (
        "the fixture must leave the old commit outside HEAD's history"
    )
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/main"
    ).stdout.strip() == old, "the fixture must start with a stale tracking ref"

    result = run_installer_in(home, env)

    assert result.returncode == 0, result.stderr
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "refs/remotes/origin/main"
    ).stdout.strip() == old, (
        "a safe update must not drop the ref that alone retains the old commit"
    )
    assert run_git(
        env, "-C", str(checkout), "cat-file", "-e", old, check=False
    ).returncode == 0, "the old commit must still resolve"
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip() == new
    installed = home / ".codex" / "skills" / "rust-router" / "SKILL.md"
    assert "rewritten default" in installed.read_text(encoding="utf-8")


def test_installer_reports_an_unreadable_catalogue_origin(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """An unreadable origin fails without touching the checkout."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    run_git(
        env, "-C", str(checkout), "remote", "set-url", "origin",
        str(tmp_path / "missing-origin"),
    )
    head_before = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    text_before = skill.read_text(encoding="utf-8")

    result = run_installer_in(home, env)

    assert result.returncode != 0, (
        "install-skills must fail when the catalogue origin is unreadable: "
        f"expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert "cannot read the origin branches" in result.stderr, result.stderr
    assert str(checkout) in result.stderr, result.stderr
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip() == head_before, "the refusal must leave HEAD unchanged"
    assert skill.read_text(encoding="utf-8") == text_before, (
        "the refusal must leave the working tree unchanged"
    )


def test_installer_reports_a_remote_without_a_default_branch(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A remote that advertises no HEAD symref fails without a checkout move."""
    env = local_installer_repositories
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    fixture = tmp_path / "fixtures" / "rust-skill"
    run_git(env, "-C", str(fixture), "checkout", "--quiet", "--detach", "main")
    head_before = run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip()
    skill = checkout / "skills" / "rust-router" / "SKILL.md"
    text_before = skill.read_text(encoding="utf-8")

    result = run_installer_in(home, env)

    assert result.returncode != 0, (
        "install-skills must fail when the remote advertises no default: "
        f"expected a non-zero exit but got 0; stdout={result.stdout!r}"
    )
    assert "advertises no default branch" in result.stderr, result.stderr
    assert str(checkout) in result.stderr, result.stderr
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip() == head_before, "the refusal must leave HEAD unchanged"
    assert skill.read_text(encoding="utf-8") == text_before, (
        "the refusal must leave the working tree unchanged"
    )


def test_installer_deepens_a_shallow_checkout_before_the_safety_check(
    tmp_path: Path, local_installer_repositories: dict[str, str]
) -> None:
    """A shallow older commit is recognized once the history is deepened."""
    env = local_installer_repositories
    fixture = tmp_path / "fixtures" / "rust-skill"
    marker = fixture / "skills" / "rust-router" / "SKILL.md"
    marker.write_text(
        marker.read_text(encoding="utf-8") + "second commit\n", encoding="utf-8"
    )
    run_git(env, "-C", str(fixture), "add", "--all")
    run_git(
        env,
        "-C", str(fixture),
        "-c", "user.name=Test User",
        "-c", "user.email=test@example.invalid",
        "commit", "--quiet", "-m", "second commit",
    )
    tip = run_git(env, "-C", str(fixture), "rev-parse", "HEAD").stdout.strip()
    older = run_git(
        env, "-C", str(fixture), "rev-parse", "HEAD~1"
    ).stdout.strip()
    home = tmp_path / "home"
    checkout = home / "git" / "rust-skill"
    checkout.parent.mkdir(parents=True)
    run_git(
        env,
        "clone", "--quiet", "--depth", "1",
        "https://github.com/leynos/rust-skill.git", str(checkout),
    )
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "--is-shallow-repository"
    ).stdout.strip() == "true", "the fixture must start shallow"
    run_git(
        env, "-C", str(checkout), "fetch", "--quiet", "--depth", "1",
        "origin", older,
    )
    run_git(
        env, "-C", str(checkout), "checkout", "--quiet", "--detach", older
    )

    result = run_installer_in(home, env)

    assert result.returncode == 0, result.stderr
    branch = run_git(
        env, "-C", str(checkout), "rev-parse", "--abbrev-ref", "HEAD"
    ).stdout.strip()
    assert branch == "main", (
        f"install-skills must move the checkout to the default: got {branch!r}"
    )
    assert run_git(
        env, "-C", str(checkout), "rev-parse", "HEAD"
    ).stdout.strip() == tip, "the checkout must land on the default tip"
    installed = home / ".codex" / "skills" / "rust-router" / "SKILL.md"
    assert "second commit" in installed.read_text(encoding="utf-8")
