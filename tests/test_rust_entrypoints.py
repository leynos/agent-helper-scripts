"""Process-level tests for the split Rust bootstrap entrypoints.

The tests execute the shell entrypoints through cuprum and intercept dangerous
external commands with cmd-mox. This keeps coverage close to the real scripts
without touching package-manager state, remote Git repositories, or the real
home directory.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from random import Random
from pathlib import Path

from cmd_mox import CmdMox, skip_if_unsupported
from cmd_mox.ipc import Invocation
from cuprum import ExecutionContext, Program, ProgramCatalogue, ProjectSettings, scoped, sh


skip_if_unsupported()

REPO_ROOT = Path(__file__).resolve().parents[1]
BASH_PATH = Path(shutil.which("bash") or "/usr/bin/bash").resolve()
BASH = Program(BASH_PATH.as_posix())
CATALOGUE = ProgramCatalogue(
    projects=(
        ProjectSettings(
            name="agent-helper-scripts-entrypoint-tests",
            programs=(BASH,),
            documentation_locations=("docs/cuprum-users-guide.md",),
            noise_rules=(),
        ),
    ),
)


def run_bash(
    *args: str,
    cwd: Path,
    env: dict[str, str],
):
    """Run a Bash command through the cuprum allowlist.

    Parameters
    ----------
    *args : str
        Command arguments passed to the Bash executable.
    cwd : Path
        Working directory for the process.
    env : dict[str, str]
        Environment variables for the process.

    Returns
    -------
    CommandResult
        Cuprum result object with exit code, stdout and stderr.

    Raises
    ------
    OSError
        Raised by process startup failures such as a missing executable.

    Notes
    -----
    The test catalogue allows only the configured Bash executable.
    """
    cmd = sh.make(BASH, catalogue=CATALOGUE)(*args)
    child_env = {"BASH_ENV": "", **env}
    with scoped(catalogue=CATALOGUE):
        return cmd.run_sync(context=ExecutionContext(cwd=cwd, env=child_env))


def write_script(path: Path, body: str) -> None:
    """Write an executable Bash helper script.

    Parameters
    ----------
    path : Path
        Destination script path.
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

    Notes
    -----
    The generated script uses ``set -euo pipefail``.
    """
    path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n")
    path.chmod(0o755)


def copy_entrypoint_files(target: Path, *names: str) -> None:
    """Copy repository entrypoint files into a test workspace.

    Parameters
    ----------
    target : Path
        Directory that receives copied files.
    *names : str
        Repository-root file names to copy.

    Returns
    -------
    None
        Files are copied and made executable.

    Raises
    ------
    OSError
        Raised when copying or chmod fails.

    Notes
    -----
    Tests use copied scripts so each run can mutate an isolated workspace.
    """
    for name in names:
        shutil.copy2(REPO_ROOT / name, target / name)
        (target / name).chmod(0o755)


def copy_installer_files(target: Path) -> None:
    """Copy ``install-sub-agents`` with the installer and manifest it reads."""
    copy_entrypoint_files(target, "bootstrap-adapters", "bootstrap-common", "install-sub-agents")
    ignore = shutil.ignore_patterns("__pycache__")
    (target / "agents").mkdir()
    shutil.copy2(
        REPO_ROOT / "tests/fixtures/install_sub_agents.yml",
        target / "agents/subagents.yml",
    )
    shutil.copytree(
        REPO_ROOT / "scripts/agent_install",
        target / "scripts/agent_install",
        ignore=ignore,
    )
    shutil.copy2(REPO_ROOT / "scripts/install_sub_agents_cli.py", target / "scripts")


def installer_env(home: Path) -> dict[str, str]:
    """Return the installer's environment: a temporary HOME and uv's caches."""
    settings = {
        variable: subprocess.run(
            ["uv", command, "dir"], check=True, capture_output=True, text=True
        ).stdout.strip()
        for variable, command in (
            ("UV_CACHE_DIR", "cache"),
            ("UV_PYTHON_INSTALL_DIR", "python"),
        )
    }
    return {"HOME": home.as_posix(), **settings}


def selected_helper_names(*, include_ai: bool = False) -> list[str]:
    """Return helper script names selected by the default bootstrap.

    Parameters
    ----------
    include_ai : bool, optional
        Include ``get-ai-tooling`` when true.

    Returns
    -------
    list[str]
        Ordered helper names expected to run during the home phase.

    Notes
    -----
    The order mirrors ``bootstrap-common`` defaults used by the tests.
    """
    names = [
        "get-rust-tooling",
        "rust-setup",
        "get-markdown-tooling",
        "get-github-tooling",
        "get-python-tooling",
        "install-skills",
        "install-hooks",
        "install-sub-agents",
    ]
    if include_ai:
        names.append("get-ai-tooling")
    return names


def create_helper_checkout(
    path: Path,
    *,
    include_ai: bool = False,
    git_as_file: bool = False,
    include_sweep_cli: bool = True,
) -> None:
    """Create a mock managed helper checkout.

    Parameters
    ----------
    path : Path
        Checkout directory to create.
    include_ai : bool, optional
        Include a mock ``get-ai-tooling`` helper when true.
    git_as_file : bool, optional
        Write ``.git`` as a file to emulate Git worktree checkouts.
    include_sweep_cli : bool, optional
        Write the sweep CLI and parser modules when true.

    Returns
    -------
    None
        The checkout directory and mock helper scripts are written in place.

    Raises
    ------
    OSError
        Raised when directories or helper scripts cannot be created.

    Notes
    -----
    Each mock helper appends its name to ``RUN_LOG`` when executed.
    """
    path.mkdir(parents=True)
    if git_as_file:
        (path / ".git").write_text("gitdir: ../real-git-dir\n")
    else:
        (path / ".git").mkdir()
    for helper_name in selected_helper_names(include_ai=include_ai):
        write_script(
            path / helper_name,
            f'printf "%s\\n" "{helper_name}" >> "${{RUN_LOG:?}}"',
        )
    if include_sweep_cli:
        scripts_directory = path / "scripts"
        scripts_directory.mkdir()
        (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
        (scripts_directory / "adr_serial_sweep_parse.py").write_text("# parse\n")


def create_system_helper_checkout(path: Path) -> None:
    """Create a mock temporary helper checkout for the system phase.

    Parameters
    ----------
    path : Path
        Temporary checkout directory to populate.

    Returns
    -------
    None
        System-phase helper scripts and package metadata are written in place.

    Raises
    ------
    OSError
        Raised when checkout files cannot be created.

    Notes
    -----
    The mock ``apt-update-if-stale`` records calls instead of touching APT.
    """
    path.mkdir(parents=True)
    (path / ".git").mkdir()
    write_script(
        path / "add-repositories",
        'printf "%s\\n" "add-repositories" >> "${RUN_LOG:?}"',
    )
    write_script(
        path / "apt-update-if-stale",
        'printf "%s\\n" "apt-update-if-stale" >> "${RUN_LOG:?}"',
    )
    write_script(
        path / "install-required-apt-packages",
        'printf "install-required" >> "${RUN_LOG:?}"\n'
        'for arg in "$@"; do printf " %s" "${arg##*/}" >> "${RUN_LOG:?}"; done\n'
        'printf "\\n" >> "${RUN_LOG:?}"',
    )
    for helper_name in selected_helper_names():
        (path / helper_name).write_text("# requires-apt-packages: test-package\n")


def test_rust_entrypoint_dispatches_selected_phase(tmp_path: Path) -> None:
    """The wrapper dispatches only the explicitly selected phase."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")
    run_log = tmp_path / "run.log"
    write_script(
        tmp_path / "rust-entrypoint-system",
        'printf "%s\\n" "system" >> "${RUN_LOG:?}"',
    )
    write_script(
        tmp_path / "rust-entrypoint-home",
        'printf "%s\\n" "home" >> "${RUN_LOG:?}"',
    )

    result = run_bash(
        str(tmp_path / "rust-entrypoint"),
        cwd=tmp_path,
        env={"RUN_LOG": run_log.as_posix(), "RUST_ENTRYPOINT_PHASE": "system"},
    )

    actual_lines = run_log.read_text().splitlines()
    assert result.exit_code == 0, (
        "system phase dispatch should succeed: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert actual_lines == ["system"], (
        "system phase dispatch should run only the system entrypoint: "
        f"expected ['system'] but got {actual_lines!r}"
    )


def test_rust_entrypoint_both_runs_system_then_home(tmp_path: Path) -> None:
    """The wrapper defaults to running system phase before home phase."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")
    run_log = tmp_path / "run.log"
    write_script(
        tmp_path / "rust-entrypoint-system",
        'printf "%s\\n" "system" >> "${RUN_LOG:?}"',
    )
    write_script(
        tmp_path / "rust-entrypoint-home",
        'printf "%s\\n" "home" >> "${RUN_LOG:?}"',
    )

    result = run_bash(
        str(tmp_path / "rust-entrypoint"),
        cwd=tmp_path,
        env={"RUN_LOG": run_log.as_posix()},
    )

    actual_lines = run_log.read_text().splitlines()
    assert result.exit_code == 0, (
        "both phase dispatch should succeed: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert actual_lines == ["system", "home"], (
        "both phase dispatch should run system then home: "
        f"expected ['system', 'home'] but got {actual_lines!r}"
    )


def test_rust_entrypoint_clones_delegates_when_run_from_stdin(tmp_path: Path) -> None:
    """The wrapper clones split delegates when executed without local files."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")
    bin_dir = tmp_path / "bin"
    managed_checkout = tmp_path / "home" / "git" / "agent-helper-scripts"
    run_log = tmp_path / "run.log"
    bin_dir.mkdir()
    write_script(
        bin_dir / "git",
        r'''
if [[ "$1" != clone ]]; then
  printf 'unexpected git command: %s\n' "$*" >&2
  exit 1
fi
checkout_dir=${@: -1}
mkdir -p "${checkout_dir}/.git"
printf '#!/usr/bin/env bash\nset -euo pipefail\nprintf "%%s\\n" system >> "${RUN_LOG:?}"\n' > "${checkout_dir}/rust-entrypoint-system"
printf '#!/usr/bin/env bash\nset -euo pipefail\nprintf "%%s\\n" home >> "${RUN_LOG:?}"\n' > "${checkout_dir}/rust-entrypoint-home"
chmod +x "${checkout_dir}/rust-entrypoint-system" "${checkout_dir}/rust-entrypoint-home"
printf 'git %s\n' "$*" >> "${RUN_LOG:?}"
''',
    )

    result = run_bash(
        "-c",
        '"${BASH_FOR_STDIN:?}" -s < rust-entrypoint',
        cwd=tmp_path,
        env={
            "BASH_FOR_STDIN": BASH_PATH.as_posix(),
            "HOME": (tmp_path / "home").as_posix(),
            "HELPER_TOOLS_REPO_BRANCH": "test-branch",
            "HELPER_TOOLS_REPO_URL": "https://example.invalid/agent-helper-scripts.git",
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "RUN_LOG": run_log.as_posix(),
        },
    )

    assert result.exit_code == 0, (
        "stdin wrapper dispatch should succeed after cloning delegates: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    actual_lines = run_log.read_text().splitlines()
    assert actual_lines[0] == (
        "git clone --branch test-branch --single-branch --depth 1 "
        f"https://example.invalid/agent-helper-scripts.git {managed_checkout}"
    ), f"stdin wrapper should clone into the managed checkout: {actual_lines!r}"
    assert actual_lines[1:] == ["system", "home"], (
        "stdin wrapper should run cloned delegates in both-phase order: "
        f"expected ['system', 'home'] after clone but got {actual_lines[1:]!r}"
    )


def test_rust_entrypoint_rejects_unknown_phase(tmp_path: Path) -> None:
    """The wrapper rejects unsupported RUST_ENTRYPOINT_PHASE values."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")

    result = run_bash(
        str(tmp_path / "rust-entrypoint"),
        cwd=tmp_path,
        env={"RUST_ENTRYPOINT_PHASE": "sideways"},
    )

    assert result.exit_code == 2, (
        "unknown phase should exit with usage error: "
        f"expected 2 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert "Unknown RUST_ENTRYPOINT_PHASE: sideways" in (result.stderr or ""), (
        "unknown phase should name the rejected value: "
        f"stderr was {result.stderr!r}"
    )


def test_rust_entrypoint_enables_trace_when_requested(tmp_path: Path) -> None:
    """WITH_TRACE enables Bash xtrace in the wrapper without changing dispatch."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")
    run_log = tmp_path / "run.log"
    write_script(
        tmp_path / "rust-entrypoint-system",
        'printf "%s\\n" "system" >> "${RUN_LOG:?}"',
    )

    result = run_bash(
        str(tmp_path / "rust-entrypoint"),
        cwd=tmp_path,
        env={
            "RUN_LOG": run_log.as_posix(),
            "RUST_ENTRYPOINT_PHASE": "system",
            "WITH_TRACE": "1",
        },
    )

    actual_lines = run_log.read_text().splitlines()
    assert result.exit_code == 0, (
        "traced system phase dispatch should succeed: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert actual_lines == ["system"], (
        "traced system phase dispatch should still run the selected phase: "
        f"expected ['system'] but got {actual_lines!r}"
    )
    assert "+ exec bash" in (result.stderr or ""), (
        "WITH_TRACE should enable xtrace output: "
        f"stderr was {result.stderr!r}"
    )


def test_rust_entrypoint_does_not_trace_by_default(tmp_path: Path) -> None:
    """Bash xtrace must be absent when WITH_TRACE is unset."""
    copy_entrypoint_files(tmp_path, "rust-entrypoint")
    run_log = tmp_path / "run.log"
    write_script(
        tmp_path / "rust-entrypoint-system",
        'printf "%s\\n" "system" >> "${RUN_LOG:?}"',
    )
    env = {**os.environ, "HOME": str(tmp_path), "RUN_LOG": run_log.as_posix()}
    env["RUST_ENTRYPOINT_PHASE"] = "system"
    env.pop("WITH_TRACE", None)

    result = run_bash(
        str(tmp_path / "rust-entrypoint"),
        cwd=tmp_path,
        env=env,
    )

    assert result.exit_code == 0, (
        "system phase dispatch should succeed without tracing: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert "+ " not in (result.stderr or ""), (
        "xtrace output must not appear when WITH_TRACE is unset"
    )


def test_home_phase_runs_selected_helpers_without_system_commands(
    tmp_path: Path,
    snapshot,
) -> None:
    """Home phase runs helper scripts without invoking system commands."""
    copy_entrypoint_files(tmp_path, "bootstrap-adapters", "bootstrap-common", "rust-entrypoint-home")
    home = tmp_path / "home"
    helper_checkout = tmp_path / "helpers"
    run_log = tmp_path / "run.log"
    home.mkdir()
    create_helper_checkout(helper_checkout, include_ai=True, git_as_file=True)

    with CmdMox() as mox:
        mox.stub("git").runs(git_home_handler)
        mox.stub("uv").returns()
        mox.stub("bun").returns()
        mox.stub("rustup").returns()
        for forbidden in (
            "apt-get",
            "apt-update-if-stale",
            "install",
            "update-ca-certificates",
            "realpath",
            "ln",
        ):
            mox.register_command(forbidden)
        mox.replay()
        result = run_bash(
            str(tmp_path / "rust-entrypoint-home"),
            cwd=tmp_path,
            env={
                "HOME": home.as_posix(),
                "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
                "RUN_LOG": run_log.as_posix(),
                "WITH_AI_TOOLING": "1",
            },
        )

    run_log_text = run_log.read_text()
    bashrc_text = (home / ".bashrc").read_text()
    profile_text = (home / ".profile").read_text()
    forbidden_calls = forbidden_invocations(mox.journal)
    assert result.exit_code == 0, (
        "home phase should succeed: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    assert run_log_text == snapshot
    assert 'export PATH="' in bashrc_text, (
        "home phase should write PATH export block to .bashrc: "
        f".bashrc content was {bashrc_text!r}"
    )
    assert ".bashrc" in profile_text, (
        "home phase should make .profile source .bashrc: "
        f".profile content was {profile_text!r}"
    )
    assert not forbidden_calls, (
        "home phase should not invoke system commands: "
        f"forbidden calls were {forbidden_calls!r}"
    )


def git_home_recording_handler(run_log: Path):
    """Build a git stub that records sparse-checkout calls to ``run_log``."""

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Handle one home-phase git invocation."""
        if invocation.args == ["version"]:
            return ("git version 2.45.0\n", "", 0)
        if invocation.args and invocation.args[0] == "sparse-checkout":
            with run_log.open("a") as handle:
                handle.write(f"git {' '.join(invocation.args)}\n")
        if "rev-parse" in invocation.args:
            return ("true\n", "", 0)
        return ("", "", 0)

    return handler


def kopia_recording_handler(kopia_log: Path):
    """Build a kopia stub that records its subcommands."""

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Record one kopia invocation."""
        with kopia_log.open("a") as handle:
            handle.write(f"{' '.join(invocation.args)}\n")
        return ("", "", 0)

    return handler


def test_home_phase_fails_before_kopia_when_the_sweep_cli_is_missing(
    tmp_path: Path,
) -> None:
    """A missing sweep CLI stops the home phase before any Kopia snapshot."""
    copy_entrypoint_files(
        tmp_path,
        "bootstrap-adapters",
        "bootstrap-common",
        "rust-entrypoint-home",
    )
    home = tmp_path / "home"
    helper_checkout = tmp_path / "helpers"
    run_log = tmp_path / "run.log"
    kopia_log = tmp_path / "kopia.log"
    home.mkdir()
    create_helper_checkout(
        helper_checkout, git_as_file=True, include_sweep_cli=False
    )

    with CmdMox() as mox:
        mox.stub("git").runs(git_home_handler)
        mox.stub("uv").returns()
        mox.stub("bun").returns()
        mox.stub("rustup").returns()
        mox.stub("kopia").runs(kopia_recording_handler(kopia_log))
        mox.replay()
        result = run_bash(
            str(tmp_path / "rust-entrypoint-home"),
            cwd=tmp_path,
            env={
                "HOME": home.as_posix(),
                "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
                "RUN_LOG": run_log.as_posix(),
                "KOPIA_BUCKET": "test-bucket",
            },
        )

    assert result.exit_code != 0, (result.exit_code, result.stderr)
    assert "adr-serial-sweep CLI is missing" in result.stderr, result.stderr
    assert (
        not kopia_log.exists()
        or "snapshot create" not in kopia_log.read_text()
    )


def test_home_phase_reapplies_the_shared_sparse_selection(
    tmp_path: Path,
) -> None:
    """The home phase restores the shared selection after the helpers run."""
    copy_entrypoint_files(
        tmp_path,
        "bootstrap-adapters",
        "bootstrap-common",
        "rust-entrypoint-home",
    )
    home = tmp_path / "home"
    helper_checkout = tmp_path / "helpers"
    run_log = tmp_path / "run.log"
    home.mkdir()
    create_helper_checkout(helper_checkout, git_as_file=True)

    with CmdMox() as mox:
        mox.stub("git").runs(git_home_recording_handler(run_log))
        mox.stub("uv").returns()
        mox.stub("bun").returns()
        mox.stub("rustup").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "rust-entrypoint-home"),
            cwd=tmp_path,
            env={
                "HOME": home.as_posix(),
                "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
                "RUN_LOG": run_log.as_posix(),
            },
        )

    assert result.exit_code == 0, (result.exit_code, result.stderr)
    lines = run_log.read_text().splitlines()
    sparse_lines = [
        index
        for index, line in enumerate(lines)
        if line.startswith("git sparse-checkout set")
    ]
    assert sparse_lines, lines
    assert lines.index("install-sub-agents") < sparse_lines[-1], lines
    restore = lines[sparse_lines[-1]]
    assert "scripts/adr_serial_sweep_cli.py" in restore, restore
    assert "scripts/adr_serial_sweep_parse.py" in restore, restore


def test_system_phase_uses_temporary_checkout_and_installs_system_packages(
    tmp_path: Path,
    snapshot,
) -> None:
    """System phase uses a temporary checkout and installs package metadata."""
    copy_entrypoint_files(tmp_path, "bootstrap-adapters", "bootstrap-common", "rust-entrypoint-system")
    home = tmp_path / "home"
    run_log = tmp_path / "run.log"
    home.mkdir()

    with CmdMox() as mox:
        mox.stub("git").runs(lambda invocation: git_system_handler(invocation, run_log))
        mox.stub("sudo").runs(lambda invocation: sudo_system_handler(invocation, run_log))
        mox.stub("install").returns()
        mox.stub("apt-get").runs(lambda invocation: log_invocation(invocation, run_log))
        mox.stub("mv").runs(lambda invocation: log_invocation(invocation, run_log))
        mox.stub("sh").returns()
        mox.stub("update-ca-certificates").runs(
            lambda invocation: log_invocation(invocation, run_log)
        )
        mox.stub("realpath").returns(stdout="/usr/bin/ld.bfd\n")
        mox.stub("ln").runs(lambda invocation: log_invocation(invocation, run_log))
        mox.replay()
        result = run_bash(
            str(tmp_path / "rust-entrypoint-system"),
            cwd=tmp_path,
            env={
                "HOME": home.as_posix(),
                "RUN_LOG": run_log.as_posix(),
                "UBUNTU_APT_MIRROR": "https://mirror.example.invalid/ubuntu/",
                # Pin the codename so the phase stays deterministic regardless of
                # the host's /etc/os-release (RHEL derivatives omit VERSION_CODENAME).
                "UBUNTU_CODENAME": "noble",
            },
        )

    assert result.exit_code == 0, (
        "system phase should succeed: "
        f"expected 0 but got {result.exit_code}; stderr={result.stderr!r}"
    )
    run_log_text = run_log.read_text()
    log_lines = run_log_text.splitlines()
    clone_lines = [line for line in log_lines if line.startswith("git clone ")]
    assert clone_lines, (
        "system phase should log the git clone invocation: "
        f"log lines were {log_lines!r}"
    )
    cloned_checkout = Path(clone_lines[0].split()[-1])
    normalized_run_log_text = run_log_text.replace(
        cloned_checkout.as_posix(),
        "<temporary-helper-checkout>",
    )
    normalized_run_log_text = re.sub(
        r"/\S*/tmp\.\S+",
        "<temporary-ubuntu-sources>",
        normalized_run_log_text,
    )
    normalized_run_log_text = "\n".join(
        line
        for line in normalized_run_log_text.splitlines()
        if not line.startswith("mv -n -- /etc/apt/")
    )
    normalized_run_log_text = f"{normalized_run_log_text}\n"
    assert normalized_run_log_text == snapshot
    assert not cloned_checkout.exists(), (
        "temporary system helper checkout should be cleaned up: "
        f"found checkout at {cloned_checkout}"
    )


def test_install_sub_agents_preserves_user_config_before_legacy_block(
    tmp_path: Path,
    snapshot,
) -> None:
    """install-sub-agents preserves user config and writes Codex profiles."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    config_path.write_text(
        """[features]
user_feature = true

[profiles.default]
model = "gpt-5.5"

[agents.custom]
config_file = "agents/custom.toml"

[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true

[agents]
max_threads = 6
max_depth = 1

[agents.wyvern]
config_file = "agents/wyvern.toml"
nickname_candidates = [
  "LegacyWyvernNick",
]

[agents.scribe]
config_file = "agents/scribe.toml"
nickname_candidates = [
  "LegacyScribeNick",
]

[profiles.after]
approval_policy = "never"
"""
    )

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    assert result.exit_code == 0, result.stderr
    updated_config = config_path.read_text()
    assert updated_config == snapshot
    assert "gpt-5.5" not in result.stdout, (
        "install-sub-agents should not print user config values: "
        f"stdout was {result.stdout!r}"
    )
    assert "Updated Codex sub-agent config at" in result.stdout, (
        "install-sub-agents should print a non-sensitive update message: "
        f"stdout was {result.stdout!r}"
    )
    config = tomllib.loads(updated_config)
    for name in ("wyvern", "scribe"):
        definition = tomllib.loads((codex_dir / f"agents/{name}.toml").read_text())
        assert definition["model"] == "fixture-model"
        assert definition["model_reasoning_effort"] == "high"
        assert config["agents"][name]["config_file"] == f"agents/{name}.toml"
    assert config["features"]["user_feature"] is True
    assert config["agents"]["custom"] == {"config_file": "agents/custom.toml"}


def test_install_sub_agents_rejects_unclosed_legacy_config_block(
    tmp_path: Path,
) -> None:
    """install-sub-agents preserves config when legacy cleanup cannot close."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    original_config = """[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true

[agents]
max_threads = 6
max_depth = 1

[agents.wyvern]
config_file = "agents/wyvern.toml"
nickname_candidates = [
  "LegacyWyvernNick",
]

[agents.scribe]
config_file = "agents/scribe.toml"
nickname_candidates = [
  "LegacyScribeNick",
"""
    config_path.write_text(original_config)

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    assert result.exit_code != 0, (
        "unclosed legacy config should fail: "
        f"exit code was {result.exit_code}; stderr was {result.stderr!r}"
    )
    assert "legacy Codex config block was not closed" in result.stderr, (
        "failure should explain the unclosed legacy block: "
        f"stderr was {result.stderr!r}"
    )
    rewritten_config = config_path.read_text()
    assert rewritten_config == original_config, (
        "unclosed legacy config should not be rewritten: "
        f"expected {original_config!r} but got {rewritten_config!r}"
    )
    assert "### BEGIN agent-helper-scripts sub-agent config" not in rewritten_config, (
        "managed block should not be appended after parse failure: "
        f"config was {rewritten_config!r}"
    )


def test_install_sub_agents_leaves_randomized_nonlegacy_candidates_untouched(
    tmp_path: Path,
) -> None:
    """Partial candidates are not cleaned up, and repeated tables are refused."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    preserved_sections = [
        "[features]\nchild_agents_m = true\nsqlite = true\n",
        "[features]\nchild_agents_md = true\nuser_owned = true\n",
        "[agents]\nmax_threads = 6\nuser_line = true\n",
        "[agents.wyvern]\nconfig_file = \"agents/not-wyvern.toml\"\n",
        "[agents.scribe]\nconfig_file = \"agents/not-scribe.toml\"\n",
        "[profiles.interleaved]\nmodel = \"gpt-5.5\"\n",
    ]
    Random(20260426).shuffle(preserved_sections)
    original_config = "\n".join(preserved_sections)
    config_path.write_text(original_config)

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    assert result.exit_code != 0, result.stdout
    assert "not valid TOML" in result.stderr, result.stderr
    assert config_path.read_text() == original_config, (
        "an unusable config should be left exactly as it was"
    )
    assert not (codex_dir / "agents").exists(), "nothing should be installed"
    assert "gpt-5.5" not in result.stdout + result.stderr


def test_install_sub_agents_refuses_duplicate_features_sections(
    tmp_path: Path,
) -> None:
    """Duplicate non-legacy features sections are reported, not dropped."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    complete_features = """[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true
"""
    partial_features = """[features]
sqlite = true
user_owned = true
"""
    original_config = f"""{complete_features}
{partial_features}
[profiles.default]
model = "gpt-5.5"
"""
    config_path.write_text(original_config)

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    assert result.exit_code != 0, result.stdout
    assert "not valid TOML" in result.stderr, result.stderr
    assert config_path.read_text() == original_config, (
        "an unusable config should be left exactly as it was"
    )
    assert not (codex_dir / "agents").exists(), "nothing should be installed"
    assert "gpt-5.5" not in result.stdout + result.stderr


def test_install_sub_agents_handles_multiple_complete_legacy_blocks(
    tmp_path: Path,
) -> None:
    """Legacy cleanup fails safely when a later complete block is unclosed."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    original_config = """[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true

[agents]
max_threads = 6
max_depth = 1

[agents.wyvern]
config_file = "agents/wyvern.toml"
nickname_candidates = [
  "FirstWyvernNick",
]

[agents.scribe]
config_file = "agents/scribe.toml"
nickname_candidates = [
  "FirstScribeNick",
]

[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true

[agents]
max_threads = 6
max_depth = 1

[agents.wyvern]
config_file = "agents/wyvern.toml"
nickname_candidates = [
  "SecondWyvernNick",
]

[agents.scribe]
config_file = "agents/scribe.toml"
nickname_candidates = [
  "SecondScribeNick",
"""
    config_path.write_text(original_config)

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    rewritten_config = config_path.read_text()
    assert result.exit_code != 0, (
        "multiple legacy blocks with an unclosed second block should fail: "
        f"exit code was {result.exit_code}; stderr was {result.stderr!r}"
    )
    assert "legacy Codex config block was not closed" in result.stderr, (
        "failure should explain the unclosed legacy block: "
        f"stderr was {result.stderr!r}"
    )
    assert rewritten_config == original_config, (
        "failed cleanup should leave multiple legacy blocks unchanged: "
        f"expected {original_config!r} but got {rewritten_config!r}"
    )


def test_install_sub_agents_rejects_unclosed_legacy_config_after_scribe_file(
    tmp_path: Path,
) -> None:
    """Legacy cleanup fails safely when EOF occurs after scribe config."""
    copy_installer_files(tmp_path)
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    config_path = codex_dir / "config.toml"
    home.mkdir()
    codex_dir.mkdir()
    original_config = """[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true

[agents]
max_threads = 6
max_depth = 1

[agents.wyvern]
config_file = "agents/wyvern.toml"

[agents.scribe]
config_file = "agents/scribe.toml"
"""
    config_path.write_text(original_config)

    with CmdMox() as mox:
        mox.stub("vendcurl").runs(vendcurl_context_pack_handler)
        mox.stub("tar").runs(tar_context_pack_handler)
        mox.stub("install").returns()
        mox.replay()
        result = run_bash(
            str(tmp_path / "install-sub-agents"),
            cwd=tmp_path,
            env=installer_env(home),
        )

    assert result.exit_code != 0, (
        "unclosed legacy config should fail after scribe config_file: "
        f"exit code was {result.exit_code}; stderr was {result.stderr!r}"
    )
    assert "legacy Codex config block was not closed" in result.stderr, (
        "failure should explain the unclosed legacy block: "
        f"stderr was {result.stderr!r}"
    )
    assert config_path.read_text() == original_config, config_path.read_text()


def git_home_handler(invocation: Invocation) -> tuple[str, str, int]:
    """Stub git for home-phase tests: handles version and rev-parse."""
    if invocation.args == ["version"]:
        return ("git version 2.45.0\n", "", 0)
    if "rev-parse" in invocation.args:
        return ("true\n", "", 0)
    return ("", "", 0)


def git_system_handler(invocation: Invocation, run_log: Path) -> tuple[str, str, int]:
    """Stub git for system-phase tests: logs invocations and handles clone."""
    if invocation.args == ["version"]:
        return ("git version 2.45.0\n", "", 0)
    if invocation.args and invocation.args[0] == "clone":
        checkout_target = Path(invocation.args[-1])
        preexisting = str(checkout_target.exists()).lower()
        with run_log.open("a") as handle:
            handle.write(f"clone-target-preexisting {preexisting}\n")
        create_system_helper_checkout(checkout_target)
    return log_invocation(invocation, run_log)


def log_invocation(invocation: Invocation, run_log: Path) -> tuple[str, str, int]:
    """Record a command invocation to run_log and return success."""
    argv = " ".join([invocation.command, *invocation.args])
    with run_log.open("a") as handle:
        handle.write(f"{argv}\n")
    return ("", "", 0)


def sudo_system_handler(invocation: Invocation, run_log: Path) -> tuple[str, str, int]:
    """Stub sudo by logging the privileged command it would execute."""
    args = list(invocation.args)
    if not args:
        return ("", "", 0)
    if args[0] == "env":
        args = [arg for arg in args[1:] if "=" not in arg]
    command = args[0]
    if command == "bash" and len(args) > 1:
        if args[1] == "-c" and len(args) > 4 and "fs_install" in args[2]:
            argv = " ".join(["install", *args[4:]])
            with run_log.open("a") as handle:
                handle.write(f"{argv}\n")
            return ("", "", 0)
        with run_log.open("a") as handle:
            handle.write(f"{Path(args[1]).name}\n")
        return ("", "", 0)
    argv = " ".join([command, *args[1:]])
    with run_log.open("a") as handle:
        handle.write(f"{argv}\n")
    return ("", "", 0)


def vendcurl_context_pack_handler(invocation: Invocation) -> tuple[str, str, int]:
    """Stub vendcurl to write a fake context-pack archive to the destination."""
    destination = Path(invocation.args[-1])
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.name == "checksums.sha256":
        destination.write_text(
            "0 mcp-context-pack-x86_64-unknown-linux-gnu.tar.gz\n",
        )
    else:
        destination.write_text("")
    return ("", "", 0)


def tar_context_pack_handler(invocation: Invocation) -> tuple[str, str, int]:
    """Stub tar to unpack a fake mcp-context-pack into the -C directory."""
    output_dir = Path(invocation.args[invocation.args.index("-C") + 1])
    (output_dir / "mcp-context-pack").write_text("mock context pack")
    return ("", "", 0)


def forbidden_invocations(journal: list[Invocation]) -> list[Invocation]:
    """Return command invocations that violate the home-phase boundary."""
    forbidden = {
        "apt-get",
        "apt-update-if-stale",
        "sudo",
        "install",
        "update-ca-certificates",
        "realpath",
        "ln",
    }
    return [invocation for invocation in journal if invocation.command in forbidden]
