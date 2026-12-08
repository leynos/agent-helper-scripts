"""Bootstrap delivery tests for the ADR serial namespace sweep.

These tests exercise the managed launcher, the sparse-selection restore, and
the full home installer sequence. They use real Git for sparse operations and
a small wrapper only to materialize catalogue clones.
"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import textwrap

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_get_python_tooling_installs_the_adr_sweep_launcher(
    tmp_path: Path,
) -> None:
    """The Python tooling helper symlinks adr-serial-sweep into ~/.local/bin."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    source = helper_checkout / "adr-serial-sweep"
    source.write_text(REPO_ROOT.joinpath("adr-serial-sweep").read_text())
    source.chmod(0o755)
    scripts_directory = helper_checkout / "scripts"
    scripts_directory.mkdir()
    (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    uv_log = tmp_path / "uv.log"
    uv_shim = bin_directory / "uv"
    uv_shim.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$*" >> "${UV_LOG}"\n'
        "exit 0\n"
    )
    uv_shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
        ["bash", "--norc", "--noprofile", str(REPO_ROOT / "get-python-tooling")],
        cwd=tmp_path,
        env={
            "HOME": home.as_posix(),
            "PATH": f"{bin_directory}:{os.defpath}",
            "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
            "UV_LOG": uv_log.as_posix(),
        },
        text=True,
        capture_output=True,
        check=False,
    )

    destination = home / ".local" / "bin" / "adr-serial-sweep"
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
    tmp_path: Path,
) -> None:
    """A direct invocation fails when the launcher symlink cannot be created."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    source = helper_checkout / "adr-serial-sweep"
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    source.chmod(0o755)
    scripts_directory = helper_checkout / "scripts"
    scripts_directory.mkdir()
    (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    for name, body in (
        ("uv", "#!/usr/bin/env bash\nexit 0\n"),
        ("ln", "#!/usr/bin/env bash\nexit 1\n"),
    ):
        shim = bin_directory / name
        shim.write_text(body)
        shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
        ["bash", "--norc", "--noprofile", str(REPO_ROOT / "get-python-tooling")],
        cwd=tmp_path,
        env={
            "HOME": home.as_posix(),
            "PATH": f"{bin_directory}:{os.defpath}",
            "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
        },
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert not (home / ".local" / "bin" / "adr-serial-sweep").exists()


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


def _run_get_python_tooling_with_shims(
    tmp_path: Path,
    helper_checkout: Path,
    bin_directory: Path,
    *,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run get-python-tooling with the checkout and shim directory provided."""
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": home.as_posix(),
        "PATH": f"{bin_directory}:{os.defpath}",
        "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
        ["bash", "--norc", "--noprofile", str(REPO_ROOT / "get-python-tooling")],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_get_python_tooling_restores_the_sweep_cli(tmp_path: Path) -> None:
    """A rerun restores the sparse selection before warming the CLI."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--quiet", str(helper_checkout)],
        check=True,
        capture_output=True,
    )
    source = helper_checkout / "adr-serial-sweep"
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    source.chmod(0o755)
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    git_log = tmp_path / "git.log"
    _write_restoring_git_shim(bin_directory, git_log, create_cli=True)
    uv_log = tmp_path / "uv.log"
    uv_shim = bin_directory / "uv"
    uv_shim.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$*" >> "${UV_LOG}"\n'
        "exit 0\n"
    )
    uv_shim.chmod(0o755)

    result = _run_get_python_tooling_with_shims(
        tmp_path,
        helper_checkout,
        bin_directory,
        extra_env={"UV_LOG": uv_log.as_posix()},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    sparse_calls = git_log.read_text().splitlines()
    assert any(
        line.startswith("sparse-checkout set --skip-checks")
        and "scripts/adr_serial_sweep_cli.py" in line
        for line in sparse_calls
    ), sparse_calls
    assert (helper_checkout / "scripts" / "adr_serial_sweep_cli.py").is_file()
    uv_calls = uv_log.read_text().splitlines()
    assert any(
        call.startswith("run --script ")
        and "adr_serial_sweep_cli.py --help" in call
        for call in uv_calls
    ), uv_calls


def test_get_python_tooling_reports_a_cli_missing_after_restore(
    tmp_path: Path,
) -> None:
    """A restore that still omits the CLI fails with a named diagnostic."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--quiet", str(helper_checkout)],
        check=True,
        capture_output=True,
    )
    source = helper_checkout / "adr-serial-sweep"
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    source.chmod(0o755)
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    git_log = tmp_path / "git.log"
    _write_restoring_git_shim(bin_directory, git_log, create_cli=False)
    uv_shim = bin_directory / "uv"
    uv_shim.write_text("#!/usr/bin/env bash\nexit 0\n")
    uv_shim.chmod(0o755)

    result = _run_get_python_tooling_with_shims(
        tmp_path, helper_checkout, bin_directory
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "CLI is missing" in result.stderr, result.stderr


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


def test_get_python_tooling_makes_the_launcher_symlink_absolute(
    tmp_path: Path,
) -> None:
    """A relative helper checkout produces an absolute installed symlink."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    source = helper_checkout / "adr-serial-sweep"
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    source.chmod(0o755)
    scripts_directory = helper_checkout / "scripts"
    scripts_directory.mkdir()
    (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    uv_shim = bin_directory / "uv"
    uv_shim.write_text("#!/usr/bin/env bash\nexit 0\n")
    uv_shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
        ["bash", "--norc", "--noprofile", str(REPO_ROOT / "get-python-tooling")],
        cwd=tmp_path,
        env={
            "HOME": home.as_posix(),
            "PATH": f"{bin_directory}:{os.defpath}",
            "HELPER_TOOLS_REPO_DIR": "helpers",
            "CDPATH": ".",
        },
        text=True,
        capture_output=True,
        check=False,
    )

    destination = home / ".local" / "bin" / "adr-serial-sweep"
    assert result.returncode == 0, result.stdout + result.stderr
    assert destination.is_symlink()
    target = os.readlink(destination)
    assert target.startswith("/"), target
    assert Path(target).resolve() == source.resolve()


def test_get_python_tooling_does_not_install_when_warmup_fails(
    tmp_path: Path,
) -> None:
    """A failed environment warm-up leaves no launcher behind."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    source = helper_checkout / "adr-serial-sweep"
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    source.chmod(0o755)
    scripts_directory = helper_checkout / "scripts"
    scripts_directory.mkdir()
    (scripts_directory / "adr_serial_sweep_cli.py").write_text("# cli\n")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    uv_shim = bin_directory / "uv"
    uv_shim.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in\n'
        "  run\\ --script*) exit 1 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n"
    )
    uv_shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(  # noqa: S603 - fixed bash argv, no shell.
        ["bash", "--norc", "--noprofile", str(REPO_ROOT / "get-python-tooling")],
        cwd=tmp_path,
        env={
            "HOME": home.as_posix(),
            "PATH": f"{bin_directory}:{os.defpath}",
            "HELPER_TOOLS_REPO_DIR": helper_checkout.as_posix(),
        },
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert not (home / ".local" / "bin" / "adr-serial-sweep").exists()
