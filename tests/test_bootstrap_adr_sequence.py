"""Bootstrap delivery tests for the ADR serial namespace sweep.

These tests exercise the managed launcher, the sparse-selection restore, and
the full home installer sequence. They use real Git for sparse operations and
a small wrapper only to materialize catalogue clones.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import sys
import textwrap

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class BootstrapCase:
    """Directories shared by the get-python-tooling delivery tests."""

    tmp_path: Path
    checkout: Path
    bin_directory: Path
    home: Path

    def run(
        self,
        script: str,
        *,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run one helper from ``REPO_ROOT`` against this case's checkout.

        Parameters
        ----------
        script
            Helper script name under ``REPO_ROOT``.
        environment
            Extra environment entries merged after the standard isolation.

        Returns
        -------
        subprocess.CompletedProcess[str]
            Captured output and exit status.
        """
        env = {
            "HOME": self.home.as_posix(),
            "PATH": f"{self.bin_directory}:{os.defpath}",
            "HELPER_TOOLS_REPO_DIR": self.checkout.as_posix(),
        }
        if environment:
            env.update(environment)
        return subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
            ["bash", "--norc", "--noprofile", str(REPO_ROOT / script)],
            cwd=self.tmp_path,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )


@pytest.fixture
def bootstrap_case(tmp_path: Path) -> BootstrapCase:
    """Create a helper checkout with the launcher, bin directory, and home."""
    checkout = tmp_path / "helpers"
    checkout.mkdir()
    source = checkout / "adr-serial-sweep"
    source.write_text(REPO_ROOT.joinpath("adr-serial-sweep").read_text())
    source.chmod(0o755)
    scripts_directory = checkout / "scripts"
    scripts_directory.mkdir()
    (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
    (scripts_directory / "adr_serial_sweep_parse.py").write_text("# parse\n")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    return BootstrapCase(tmp_path, checkout, bin_directory, home)


def _write_uv_shim(
    bin_directory: Path,
    *,
    log: Path | None = None,
    fail_warmup: bool = False,
) -> None:
    """Write a uv shim that optionally logs or fails the script warm-up."""
    body = "#!/usr/bin/env bash\n"
    if log is not None:
        body += f'printf "%s\\n" "$*" >> {shlex.quote(log.as_posix())}\n'
    if fail_warmup:
        body += 'case "$*" in\n  run\\ --script*) exit 1 ;;\n  *) exit 0 ;;\nesac\n'
    else:
        body += "exit 0\n"
    shim = bin_directory / "uv"
    shim.write_text(body)
    shim.chmod(0o755)


def test_get_python_tooling_installs_the_adr_sweep_launcher(
    bootstrap_case: BootstrapCase,
) -> None:
    """The Python tooling helper symlinks adr-serial-sweep into ~/.local/bin."""
    uv_log = bootstrap_case.tmp_path / "uv.log"
    _write_uv_shim(bootstrap_case.bin_directory, log=uv_log)

    result = bootstrap_case.run(
        "get-python-tooling", environment={"UV_LOG": uv_log.as_posix()}
    )

    destination = bootstrap_case.home / ".local" / "bin" / "adr-serial-sweep"
    source = bootstrap_case.checkout / "adr-serial-sweep"
    assert result.returncode == 0, result.stderr
    assert destination.is_symlink(), result.stdout + result.stderr
    assert destination.resolve() == source.resolve()
    uv_invocations = uv_log.read_text().splitlines()
    assert any(
        invocation.startswith("run --script ")
        and "adr_serial_sweep_cli.py --help" in invocation
        for invocation in uv_invocations
    ), uv_invocations


def test_get_python_tooling_propagates_a_failed_launcher_install(
    bootstrap_case: BootstrapCase,
) -> None:
    """A direct invocation fails when the launcher symlink cannot be created."""
    _write_uv_shim(bootstrap_case.bin_directory)
    ln_shim = bootstrap_case.bin_directory / "ln"
    ln_shim.write_text("#!/usr/bin/env bash\nexit 1\n")
    ln_shim.chmod(0o755)

    result = bootstrap_case.run("get-python-tooling")

    assert result.returncode != 0, result.stdout + result.stderr
    assert not (
        bootstrap_case.home / ".local" / "bin" / "adr-serial-sweep"
    ).exists()


def _write_restoring_git_shim(
    bin_directory: Path,
    git_log: Path,
    *,
    create_cli: bool,
) -> None:
    """Write a git shim that records and can materialize the sparse selection."""
    restore = (
        'mkdir -p "$HELPER_TOOLS_REPO_DIR/scripts"\n'
        ': > "$HELPER_TOOLS_REPO_DIR/scripts/adr_serial_sweep_cli.py"\n'
        if create_cli
        else ""
    )
    shim = bin_directory / "git"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1" in\n'
        "  version) printf 'git version 2.45.0\\n' ;;\n"
        "  rev-parse) printf 'true\\n' ;;\n"
        "  sparse-checkout)\n"
        f"    printf '%s\\n' \"$*\" >> {shlex.quote(git_log.as_posix())}\n"
        f"{textwrap.indent(restore, '    ')}"
        "    ;;\n"
        "esac\n"
        "exit 0\n"
    )
    shim.chmod(0o755)


def _init_checkout(checkout: Path) -> None:
    """Initialize a real Git repository at ``checkout``."""
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--quiet", str(checkout)],
        check=True,
        capture_output=True,
    )


def test_get_python_tooling_restores_the_sweep_cli(
    bootstrap_case: BootstrapCase,
) -> None:
    """A rerun restores the sparse selection before warming the CLI."""
    _init_checkout(bootstrap_case.checkout)
    (bootstrap_case.checkout / "scripts" / "adr_serial_sweep_cli.py").unlink()
    git_log = bootstrap_case.tmp_path / "git.log"
    _write_restoring_git_shim(
        bootstrap_case.bin_directory, git_log, create_cli=True
    )
    uv_log = bootstrap_case.tmp_path / "uv.log"
    _write_uv_shim(bootstrap_case.bin_directory, log=uv_log)

    result = bootstrap_case.run(
        "get-python-tooling", environment={"UV_LOG": uv_log.as_posix()}
    )

    assert result.returncode == 0, result.stdout + result.stderr
    sparse_calls = git_log.read_text().splitlines()
    assert any(
        line.startswith("sparse-checkout set --skip-checks")
        and "scripts/adr_serial_sweep_cli.py" in line
        for line in sparse_calls
    ), sparse_calls
    assert (
        bootstrap_case.checkout / "scripts" / "adr_serial_sweep_cli.py"
    ).is_file()
    uv_calls = uv_log.read_text().splitlines()
    assert any(
        call.startswith("run --script ")
        and "adr_serial_sweep_cli.py --help" in call
        for call in uv_calls
    ), uv_calls


def test_get_python_tooling_reports_a_cli_missing_after_restore(
    bootstrap_case: BootstrapCase,
) -> None:
    """A restore that still omits the CLI fails with a named diagnostic."""
    _init_checkout(bootstrap_case.checkout)
    (bootstrap_case.checkout / "scripts" / "adr_serial_sweep_cli.py").unlink()
    git_log = bootstrap_case.tmp_path / "git.log"
    _write_restoring_git_shim(
        bootstrap_case.bin_directory, git_log, create_cli=False
    )
    _write_uv_shim(bootstrap_case.bin_directory)

    result = bootstrap_case.run("get-python-tooling")

    assert result.returncode != 0, result.stdout + result.stderr
    assert "CLI is missing" in result.stderr, result.stderr


def test_get_python_tooling_makes_the_launcher_symlink_absolute(
    bootstrap_case: BootstrapCase,
) -> None:
    """A relative helper checkout produces an absolute installed symlink."""
    _write_uv_shim(bootstrap_case.bin_directory)

    result = bootstrap_case.run(
        "get-python-tooling",
        environment={"HELPER_TOOLS_REPO_DIR": "helpers", "CDPATH": "."},
    )

    destination = bootstrap_case.home / ".local" / "bin" / "adr-serial-sweep"
    source = bootstrap_case.checkout / "adr-serial-sweep"
    assert result.returncode == 0, result.stdout + result.stderr
    assert destination.is_symlink()
    target = os.readlink(destination)
    assert target.startswith("/"), target
    assert Path(target).resolve() == source.resolve()


def test_get_python_tooling_does_not_install_when_warmup_fails(
    bootstrap_case: BootstrapCase,
) -> None:
    """A failed environment warm-up leaves no launcher behind."""
    _write_uv_shim(bootstrap_case.bin_directory, fail_warmup=True)

    result = bootstrap_case.run("get-python-tooling")

    assert result.returncode != 0, result.stdout + result.stderr
    assert not (
        bootstrap_case.home / ".local" / "bin" / "adr-serial-sweep"
    ).exists()


def _populate_sequence_checkout(checkout: Path) -> None:
    """Populate and commit a real Git checkout with the home installer inputs."""
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--quiet", "--initial-branch=main", str(checkout)],
        check=True,
        capture_output=True,
    )
    for helper_name in (
        "adr-serial-sweep",
        "bootstrap-adapters",
        "bootstrap-common",
        "get-python-tooling",
        "install-hooks",
        "install-skills",
    ):
        shutil.copy2(REPO_ROOT / helper_name, checkout / helper_name)
        (checkout / helper_name).chmod(0o755)
    scripts_directory = checkout / "scripts"
    scripts_directory.mkdir()
    for module in (REPO_ROOT / "scripts").glob("adr_serial_sweep*.py"):
        shutil.copy2(module, scripts_directory / module.name)
    (checkout / "skills" / "demo").mkdir(parents=True)
    (checkout / "skills" / "demo" / "SKILL.md").write_text("# Demo\n")
    (checkout / "hooks").mkdir()
    (checkout / "hooks" / "demo.sh").write_text("#!/bin/sh\nexit 0\n")
    (checkout / "bin").mkdir()
    (checkout / "bin" / "install-hook-cmd.sh").write_text(
        "#!/bin/sh\nexit 0\n"
    )
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "-C", str(checkout), "add", "-A"],
        check=True,
        capture_output=True,
    )
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        [
            "git",
            "-C",
            str(checkout),
            "-c",
            "user.name=Sequence Test",
            "-c",
            "user.email=sequence@example.invalid",
            "commit",
            "--quiet",
            "--no-gpg-sign",
            "-m",
            "seed",
        ],
        check=True,
        capture_output=True,
    )


def _add_sequence_remote(checkout: Path, remote: Path) -> None:
    """Create a bare origin and push the checkout's main branch."""
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--bare", "--quiet", str(remote)],
        check=True,
        capture_output=True,
    )
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "-C", str(checkout), "remote", "add", "origin", str(remote)],
        check=True,
        capture_output=True,
    )
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "-C", str(checkout), "push", "--quiet", "origin", "main"],
        check=True,
        capture_output=True,
    )


def _write_sequence_shims(bin_directory: Path, real_git: str) -> None:
    """Write git, uv and fd shims that delegate sparse work to real Git."""
    git_shim = bin_directory / "git"
    git_shim.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        'if [[ "${1:-}" == "version" && "${FAKE_OLD_GIT:-0}" == "1" ]]; then\n'
        "  printf 'git version 2.36.0\\n'\n"
        "  exit 0\n"
        "fi\n"
        'if [[ "${1:-}" == "clone" ]]; then\n'
        '  target=${!#}\n'
        '  mkdir -p "$target/skills/demo"\n'
        '  printf "# Demo\\n" > "$target/skills/demo/SKILL.md"\n'
        f"  {real_git} -C \"$target\" init --quiet\n"
        f"  {real_git} -C \"$target\" add -A\n"
        f"  {real_git} -C \"$target\" -c user.name=Sequence "
        "-c user.email=sequence@example.invalid commit --quiet "
        "--no-gpg-sign -m demo\n"
        "  exit 0\n"
        "fi\n"
        f'exec {real_git} "$@"\n'
    )
    git_shim.chmod(0o755)
    uv_shim = bin_directory / "uv"
    uv_shim.write_text("#!/usr/bin/env bash\nexit 0\n")
    uv_shim.chmod(0o755)
    fd_shim = bin_directory / "fd"
    fd_shim.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        'args=("$@")\n'
        'for i in "${!args[@]}"; do\n'
        '  if [[ "${args[$i]}" == "-X" ]]; then\n'
        '    src=${args[$((i - 1))]}\n'
        '    dest=${args[$((i + 4))]}\n'
        '    mkdir -p "$dest"\n'
        '    for directory in "$src"/*/; do\n'
        '      [[ -d "$directory" ]] && cp -a "$directory" "$dest"\n'
        "    done\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        "exit 0\n"
    )
    fd_shim.chmod(0o755)


@pytest.mark.parametrize(
    "old_git", (False, True), ids=("cone", "non-cone")
)
def test_the_home_installer_sequence_keeps_the_sweep_launcher(
    tmp_path: Path,
    old_git: bool,
) -> None:
    """Real Git keeps the CLI usable through the home installer sequence."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    _populate_sequence_checkout(helper_checkout)
    _add_sequence_remote(helper_checkout, tmp_path / "remote.git")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    real_git = shutil.which("git")
    assert real_git is not None
    _write_sequence_shims(bin_directory, real_git)
    home = tmp_path / "home"
    home.mkdir()
    environment = {
        "HOME": home.as_posix(),
        "PATH": f"{bin_directory}:{os.defpath}",
        "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
        "FAKE_OLD_GIT": "1" if old_git else "0",
    }

    for installer in (
        "get-python-tooling",
        "install-skills",
        "install-hooks",
    ):
        result = subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
            ["bash", "--norc", "--noprofile", str(helper_checkout / installer)],
            cwd=tmp_path,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, (
            f"{installer} failed: {result.stdout}{result.stderr}"
        )

    cli = helper_checkout / "scripts" / "adr_serial_sweep_cli.py"
    assert cli.is_file(), "the CLI must survive the full installer sequence"
    for module in (
        "adr_serial_sweep.py",
        "adr_serial_sweep_git.py",
        "adr_serial_sweep_model.py",
        "adr_serial_sweep_order.py",
        "adr_serial_sweep_parse.py",
        "adr_serial_sweep_report.py",
    ):
        assert (helper_checkout / "scripts" / module).is_file(), module
    launcher = home / ".local" / "bin" / "adr-serial-sweep"
    assert launcher.is_symlink(), launcher
    assert launcher.resolve().is_relative_to(helper_checkout.resolve())
    help_result = subprocess.run(  # noqa: S603 - fixed interpreter argv.
        [sys.executable, str(cli), "--help"],
        cwd=tmp_path,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert help_result.returncode == 0, help_result.stderr
