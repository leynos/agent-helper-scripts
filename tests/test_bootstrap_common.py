"""Subprocess tests for shared bootstrap shell helpers."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]


def run_bootstrap_script(
    tmp_path: Path,
    body: str,
    *,
    env: dict[str, str] | None = None,
    pre_source: str = "",
) -> subprocess.CompletedProcess[str]:
    """Source bootstrap-common in Bash and run body with an isolated HOME."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    script_content = (
        "set -euo pipefail\n"
        f"{textwrap.dedent(pre_source)}\n"
        f"source {shlex.quote(str(REPO_ROOT / 'bootstrap-common'))}\n"
        f"{textwrap.dedent(body)}\n"
    )

    process_env = os.environ.copy()
    process_env.update(
        {
            "HOME": home.as_posix(),
            "PATH": os.environ["PATH"],
        },
    )
    # A caller's BASH_ENV can rewrite PATH before the script runs, which
    # defeats the command shims these tests install.
    process_env.pop("BASH_ENV", None)
    if env:
        process_env.update(env)

    return subprocess.run(  # noqa: S603,S607 - fixed bash argv, no shell or user input.
        ["bash", "--norc", "--noprofile"],
        input=script_content,
        cwd=tmp_path,
        env=process_env,
        text=True,
        capture_output=True,
        check=False,
    )


def source_replace_managed_block() -> str:
    """Return Bash code that sources canonical managed block replacement."""
    return (
        "replace_managed_block() {\n"
        "  replace_or_append_managed_block_with_sentinels \"$@\"\n"
        "}\n"
    )


def source_ensure_top_level_toml_setting() -> str:
    """Return Bash code that sources ensure_top_level_toml_setting."""
    return (
        "source <(awk '\n"
        "  /^function ensure_top_level_toml_setting[[:space:]]*[(][)]/ { emit=1 }\n"
        "  emit { print }\n"
        "  emit && /^}[[:space:]]*$/ { exit }\n"
        f"' {shlex.quote(str(REPO_ROOT / 'install-sub-agents'))})"
    )


def test_append_block_if_missing_is_idempotent(tmp_path: Path) -> None:
    """append_block_if_missing appends the requested block only once."""
    target = tmp_path / "home" / "target-profile"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        block=$'### BEGIN test block\\nexport EXAMPLE=1\\n### END test block'
        append_block_if_missing {str(target)!r} "${{block}}"
        append_block_if_missing {str(target)!r} "${{block}}"
        """,
    )

    assert result.returncode == 0, result.stderr
    contents = target.read_text()
    assert contents.count("### BEGIN test block") == 1, contents
    assert contents.count("### END test block") == 1, contents


def test_append_block_if_missing_is_safe_under_concurrent_access(
    tmp_path: Path,
) -> None:
    """Concurrent calls must not produce duplicate blocks."""
    import concurrent.futures

    target = tmp_path / ".bashrc"
    target.write_text("")
    block = "export MY_VAR=1"

    def call(worker_id: int) -> subprocess.CompletedProcess[str]:
        """Invoke append_block_if_missing once in a subprocess worker."""
        worker_path = tmp_path / f"worker-{worker_id}"
        worker_path.mkdir()
        return run_bootstrap_script(
            worker_path,
            f"""
            append_block_if_missing {shlex.quote(str(target))} {shlex.quote(block)}
            """,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(call, range(8)))

    assert all(result.returncode == 0 for result in results), [
        result.stderr for result in results
    ]
    assert target.read_text().count(block) == 1, target.read_text()


def test_fs_atomic_write_creates_temp_in_destination_directory(tmp_path: Path) -> None:
    """fs_atomic_write must use a temp file beside the destination."""
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    dest = dest_dir / "target.txt"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        printf 'hello' | fs_atomic_write {shlex.quote(str(dest))}
        """,
    )

    assert result.returncode == 0, result.stderr
    assert dest.read_text() == "hello"
    remaining = [path for path in dest_dir.iterdir() if path != dest]
    assert remaining == [], f"Stray temp files left: {remaining}"


def test_ensure_profile_path_is_idempotent(tmp_path: Path) -> None:
    """ensure_profile_path writes one PATH export block to ~/.bashrc."""
    tool_dir = tmp_path / "home" / ".local" / "bin"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        ensure_profile_path {str(tool_dir)!r}
        ensure_profile_path {str(tool_dir)!r}
        """,
    )

    assert result.returncode == 0, result.stderr
    bashrc = (tmp_path / "home" / ".bashrc").read_text()
    export_line = f'export PATH="{tool_dir}:$PATH"'
    assert bashrc.count(export_line) == 1, bashrc


def test_ensure_profile_sources_bashrc_is_idempotent(tmp_path: Path) -> None:
    """ensure_profile_sources_bashrc writes one source block to ~/.profile."""
    result = run_bootstrap_script(
        tmp_path,
        """
        ensure_profile_sources_bashrc
        ensure_profile_sources_bashrc
        """,
    )

    assert result.returncode == 0, result.stderr
    profile = (tmp_path / "home" / ".profile").read_text()
    source_line = '. "$HOME/.bashrc"'
    assert profile.count(source_line) == 1, profile


def test_ensure_runtime_path_adds_directory_to_subprocess_path(
    tmp_path: Path,
) -> None:
    """ensure_runtime_path prepends the requested directory to PATH."""
    tool_dir = tmp_path / "home" / ".local" / "bin"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        ensure_runtime_path {str(tool_dir)!r}
        printf '%s\\n' "${{PATH}}"
        """,
    )

    assert result.returncode == 0, result.stderr
    runtime_path = result.stdout.strip().splitlines()[-1]
    assert runtime_path.split(":", 1)[0] == tool_dir.as_posix(), runtime_path


def test_replace_managed_block_replaces_existing_block(tmp_path: Path) -> None:
    """replace_managed_block replaces one managed block without duplicates."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    target.write_text(
        "before = true\n"
        "### BEGIN managed marker\n"
        "old = true\n"
        "### END managed marker\n"
        "after = true\n",
    )
    extracted = source_replace_managed_block()
    assert extracted, "source_replace_managed_block() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        replace_managed_block {str(target)!r} "managed marker" $'new = true'
        """,
    )

    assert result.returncode == 0, result.stderr
    contents = target.read_text()
    expected = (
        "before = true\n"
        "after = true\n"
        "### BEGIN managed marker\n"
        "new = true\n"
        "### END managed marker\n"
    )
    assert contents == expected, contents
    assert contents.count("### BEGIN managed marker") == 1, contents
    assert contents.count("### END managed marker") == 1, contents


def test_replace_managed_block_rejects_unclosed_sentinel(tmp_path: Path) -> None:
    """replace_managed_block fails without changing an unclosed managed block."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    original = "before = true\n### BEGIN managed marker\nold = true\n"
    target.write_text(original)
    extracted = source_replace_managed_block()
    assert extracted, "source_replace_managed_block() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        replace_managed_block {str(target)!r} "managed marker" $'new = true'
        """,
    )

    assert result.returncode != 0, result.stderr
    assert "unbalanced sentinels" in result.stderr, result.stderr
    assert target.read_text() == original, target.read_text()


def test_replace_managed_block_rejects_duplicate_blocks(tmp_path: Path) -> None:
    """replace_managed_block fails without changing duplicate managed blocks."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    original = (
        "before = true\n"
        "### BEGIN managed marker\n"
        "old = true\n"
        "### END managed marker\n"
        "middle = true\n"
        "### BEGIN managed marker\n"
        "older = true\n"
        "### END managed marker\n"
        "after = true\n"
    )
    target.write_text(original)
    extracted = source_replace_managed_block()
    assert extracted, "source_replace_managed_block() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        replace_managed_block {str(target)!r} "managed marker" $'new = true'
        """,
    )

    assert result.returncode != 0, result.stderr
    assert "duplicate managed block" in result.stderr, result.stderr
    assert target.read_text() == original, target.read_text()


def test_replace_managed_block_rejects_end_before_begin(tmp_path: Path) -> None:
    """replace_managed_block fails when an end sentinel precedes its begin."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    original = (
        "before = true\n"
        "### END managed marker\n"
        "old = true\n"
        "### BEGIN managed marker\n"
        "after = true\n"
    )
    target.write_text(original)
    extracted = source_replace_managed_block()
    assert extracted, "source_replace_managed_block() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        replace_managed_block {str(target)!r} "managed marker" $'new = true'
        """,
    )

    assert result.returncode != 0, result.stderr
    assert "end sentinel appears before begin sentinel" in result.stderr, result.stderr
    assert target.read_text() == original, target.read_text()


def test_ensure_top_level_toml_setting_treats_key_as_literal(
    tmp_path: Path,
) -> None:
    """ensure_top_level_toml_setting does not treat key text as a regex."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    target.write_text("suppressXunstable_features_warning = false\n")
    extracted = source_ensure_top_level_toml_setting()
    assert extracted, "source_ensure_top_level_toml_setting() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        ensure_top_level_toml_setting {str(target)!r} 'suppress.unstable_features_warning' true
        """,
    )

    assert result.returncode == 0, result.stderr
    contents = target.read_text()
    assert contents.startswith(
        "suppress.unstable_features_warning = true\n",
    ), contents
    assert "suppressXunstable_features_warning = false" in contents, contents


def test_ensure_top_level_toml_setting_ignores_table_keys(
    tmp_path: Path,
) -> None:
    """ensure_top_level_toml_setting only replaces top-level TOML keys."""
    target = tmp_path / "home" / ".codex" / "config.toml"
    target.parent.mkdir(parents=True)
    target.write_text(
        "[features]\n"
        "suppress_unstable_features_warning = false\n"
        "\n"
        "[profiles.default]\n"
        "model = \"gpt-5.4\"\n",
    )
    extracted = source_ensure_top_level_toml_setting()
    assert extracted, "source_ensure_top_level_toml_setting() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        ensure_top_level_toml_setting {str(target)!r} suppress_unstable_features_warning true
        """,
    )

    assert result.returncode == 0, result.stderr
    contents = target.read_text()
    assert contents.startswith("suppress_unstable_features_warning = true\n"), contents
    assert "[features]\nsuppress_unstable_features_warning = false" in contents, contents


def test_ensure_top_level_toml_setting_ignores_key_inside_table(
    tmp_path: Path,
) -> None:
    """A key nested under a TOML section must not be treated as top-level."""
    toml = tmp_path / "config.toml"
    toml.write_text("[features]\nsuppress_unstable_features_warning = false\n")
    extracted = source_ensure_top_level_toml_setting()
    assert extracted, "source_ensure_top_level_toml_setting() returned empty code"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        {extracted}
        ensure_top_level_toml_setting {shlex.quote(str(toml))} suppress_unstable_features_warning true
        """,
    )

    assert result.returncode == 0, result.stderr
    content = toml.read_text()
    assert content.startswith("suppress_unstable_features_warning = true"), content
    assert "[features]\nsuppress_unstable_features_warning = false" in content, content


def test_ensure_top_level_toml_setting_is_safe_under_concurrent_access(
    tmp_path: Path,
) -> None:
    """Concurrent calls must not produce duplicate top-level keys."""
    import concurrent.futures

    toml = tmp_path / "config.toml"
    toml.write_text("")
    extracted = source_ensure_top_level_toml_setting()
    assert extracted, "source_ensure_top_level_toml_setting() returned empty code"

    def call(worker_id: int) -> subprocess.CompletedProcess[str]:
        """Invoke ensure_top_level_toml_setting once in a subprocess worker."""
        worker_path = tmp_path / f"toml-worker-{worker_id}"
        worker_path.mkdir()
        return run_bootstrap_script(
            worker_path,
            f"""
            {extracted}
            ensure_top_level_toml_setting {shlex.quote(str(toml))} my_key true
            """,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(call, range(8)))

    assert all(result.returncode == 0 for result in results), [
        result.stderr for result in results
    ]
    lines = [
        line for line in toml.read_text().splitlines() if line.startswith("my_key")
    ]
    assert len(lines) == 1, f"Expected exactly one my_key line, got: {lines}"


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        pytest.param(None, "", "MISSING", id="empty-dir"),
        pytest.param("lock", "locked", "MISSING", id="lock-file"),
        pytest.param(
            "archive.ubuntu.com_ubuntu_dists_noble_main_binary-amd64_Packages",
            "Package: bash\n",
            "OK",
            id="packages-index",
        ),
        pytest.param(
            "archive.ubuntu.com_ubuntu_dists_noble_InRelease",
            "Suite: noble\n",
            "OK",
            id="inrelease-index",
        ),
        pytest.param("Packages", "Package: bash\n", "MISSING", id="bare-packages"),
    ],
)
def test_apt_lists_exist_matches_only_real_index_files(
    tmp_path: Path,
    filename: str | None,
    content: str,
    expected: str,
) -> None:
    """apt_lists_exist recognizes only underscore-anchored APT index files."""
    lists_dir = tmp_path / "apt" / "lists"
    lists_dir.mkdir(parents=True)
    if filename is not None:
        (lists_dir / filename).write_text(content)
    result = run_bootstrap_script(
        tmp_path,
        f"""
        APT_LISTS_DIR={shlex.quote(str(lists_dir))}
        apt_lists_exist() {{
          find "${{APT_LISTS_DIR}}" \\
            -mindepth 1 \\
            -maxdepth 1 \\
            -type f \\
            -size +0c \\
            ! -name lock \\
            ! -path '*/partial/*' \\
            \\( \\
              -name '*_Packages' \\
              -o -name '*_Packages.*' \\
              -o -name '*_Sources' \\
              -o -name '*_Sources.*' \\
              -o -name '*_Release' \\
              -o -name '*_InRelease' \\
              -o -name 'Release' \\
            \\) \\
            -print \\
            -quit \\
            2>/dev/null | grep -q .
        }}
        apt_lists_exist && echo OK || echo MISSING
        """,
    )

    assert result.returncode == 0, result.stderr
    assert expected in result.stdout.splitlines(), (
        f"expected apt_lists_exist to report {expected}, got {result.stdout!r}"
    )


def test_needs_reports_missing_commands(tmp_path: Path) -> None:
    """needs succeeds when a command is absent and fails when it is present."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    present = bin_dir / "present-tool"
    present.write_text("#!/usr/bin/env bash\nexit 0\n")
    present.chmod(0o755)
    result = run_bootstrap_script(
        tmp_path,
        """
        if needs present-tool; then
          printf 'present=missing\\n'
        else
          printf 'present=available\\n'
        fi
        if needs absent-tool; then
          printf 'absent=missing\\n'
        else
          printf 'absent=available\\n'
        fi
        """,
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )

    assert result.returncode == 0, result.stderr
    assert "present=available" in result.stdout, result.stdout
    assert "absent=missing" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("version", "expected_returncode"),
    [
        ("2.38.0", 0),
        ("2.36.0", 1),
    ],
)
def test_git_supports_sparse_checkout_skip_checks_detects_version(
    tmp_path: Path,
    version: str,
    expected_returncode: int,
) -> None:
    """git_supports_sparse_checkout_skip_checks gates on Git 2.37 or newer."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git_shim = bin_dir / "git"
    git_shim.write_text(
        "#!/usr/bin/env bash\n"
        "case \"$1\" in\n"
        "  --version|version) printf 'git version "
        f"{version}"
        "\\n' ;;\n"
        "  *) exit 2 ;;\n"
        "esac\n",
    )
    git_shim.chmod(0o755)
    result = run_bootstrap_script(
        tmp_path,
        "git_supports_sparse_checkout_skip_checks",
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )

    assert result.returncode == expected_returncode, (
        "Git sparse-checkout skip-checks support detection returned "
        f"{result.returncode}, expected {expected_returncode}; "
        f"stdout={result.stdout!r}; stderr={result.stderr!r}"
    )


def test_sparse_paths_include_the_adr_sweep_helper(tmp_path: Path) -> None:
    """The managed sparse checkout carries the launcher and its two modules."""
    result = run_bootstrap_script(
        tmp_path,
        'printf "%s\\n" "${HELPER_TOOLS_SPARSE_PATHS[@]}"',
    )

    assert result.returncode == 0, result.stderr
    sparse_paths = result.stdout.splitlines()
    assert "adr-serial-sweep" in sparse_paths, sparse_paths
    assert "bootstrap-adapters" in sparse_paths, sparse_paths
    for module in (
        "scripts/adr_serial_sweep.py",
        "scripts/adr_serial_sweep_cli.py",
        "scripts/adr_serial_sweep_git.py",
        "scripts/adr_serial_sweep_model.py",
        "scripts/adr_serial_sweep_order.py",
        "scripts/adr_serial_sweep_parse.py",
        "scripts/adr_serial_sweep_report.py",
    ):
        assert module in sparse_paths, sparse_paths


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


def test_install_helper_script_copies_executable(tmp_path: Path) -> None:
    """install_helper_script copies helper content and writes mode 0755."""
    helper_checkout = tmp_path / "helpers"
    source = helper_checkout / "mock-helper"
    destination = tmp_path / "home" / ".local" / "bin" / "mock-helper"
    helper_checkout.mkdir()
    source.write_text("#!/usr/bin/env bash\nprintf 'mock helper\\n'\n")
    source.chmod(0o644)
    result = run_bootstrap_script(
        tmp_path,
        f"""
        HELPER_TOOLS_REPO_DIR={shlex.quote(str(helper_checkout))}
        install_helper_script mock-helper {shlex.quote(str(destination))}
        stat -c %a {shlex.quote(str(destination))}
        """,
    )

    assert result.returncode == 0, result.stderr
    assert destination.read_text() == source.read_text(), destination.read_text()
    assert result.stdout.splitlines()[-1] == "755", result.stdout


def test_package_scripts_for_tools_filters_helper_prefixes(tmp_path: Path) -> None:
    """package_scripts_for_tools selects only get-* and install-* helpers."""
    helper_checkout = tmp_path / "helpers"
    helper_checkout.mkdir()
    for script_name in ("get-foo", "install-bar", "some-other-script"):
        script = helper_checkout / script_name
        script.write_text("#!/usr/bin/env bash\nexit 0\n")
        script.chmod(0o755)
    result = run_bootstrap_script(
        tmp_path,
        f"""
        SELECTED_TOOLS=(get-foo install-bar some-other-script)
        package_scripts_for_tools {shlex.quote(str(helper_checkout))} "${{SELECTED_TOOLS[@]}}"
        for script in "${{PACKAGE_SCRIPTS[@]}}"; do
          basename "${{script}}"
        done
        """,
    )

    selected_scripts = result.stdout.splitlines()
    assert result.returncode == 0, result.stderr
    assert "get-foo" in selected_scripts, selected_scripts
    assert "install-bar" in selected_scripts, selected_scripts
    assert "some-other-script" not in selected_scripts, selected_scripts


def test_clone_or_update_helper_tools_repo_uses_local_git_remote(
    tmp_path: Path,
) -> None:
    """clone_or_update_helper_tools_repo can clone then update a local repo."""
    source_repo = tmp_path / "source"
    bare_repo = tmp_path / "upstream.git"
    checkout = tmp_path / "helper-checkout"
    subprocess.run(
        ["git", "init", "--initial-branch=main", source_repo.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )
    (source_repo / "bootstrap-common").write_text("# bootstrap common\n")
    (source_repo / "adr-serial-sweep").write_text("#!/usr/bin/env bash\n")
    (source_repo / "scripts").mkdir()
    for module in (
        "adr_serial_sweep.py",
        "adr_serial_sweep_cli.py",
        "adr_serial_sweep_git.py",
        "adr_serial_sweep_model.py",
        "adr_serial_sweep_order.py",
        "adr_serial_sweep_report.py",
    ):
        (source_repo / "scripts" / module).write_text("# module\n")
    subprocess.run(
        ["git", "-C", source_repo.as_posix(), "add", "--all"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            "git",
            "-C",
            source_repo.as_posix(),
            "-c",
            "user.name=Test User",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "initial",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "clone", "--bare", source_repo.as_posix(), bare_repo.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )

    result = run_bootstrap_script(
        tmp_path,
        f"""
        HELPER_TOOLS_REPO_URL=file://{bare_repo}
        HELPER_TOOLS_REPO_BRANCH=main
        HELPER_TOOLS_REPO_DIR={shlex.quote(str(checkout))}
        clone_or_update_helper_tools_repo
        test -e {shlex.quote(str(checkout / ".git"))}
        clone_or_update_helper_tools_repo
        """,
    )

    assert result.returncode == 0, (
        "clone_or_update_helper_tools_repo should clone and update local remote: "
        f"stdout={result.stdout!r}; stderr={result.stderr!r}"
    )
    assert checkout.exists(), f"helper checkout should exist at {checkout}"
    assert (checkout / ".git").exists(), f"helper checkout should contain .git at {checkout}"
    assert (checkout / "adr-serial-sweep").is_file(), (
        "the sparse checkout must include the launcher"
    )
    for module in (
        "adr_serial_sweep.py",
        "adr_serial_sweep_cli.py",
        "adr_serial_sweep_git.py",
        "adr_serial_sweep_model.py",
        "adr_serial_sweep_order.py",
        "adr_serial_sweep_report.py",
    ):
        assert (checkout / "scripts" / module).is_file(), (
            f"the sparse checkout must include {module}"
        )


def test_clone_or_update_helper_tools_repo_uses_adapter_overrides(
    tmp_path: Path,
) -> None:
    """clone_or_update_helper_tools_repo calls overridable git adapters."""
    run_log = tmp_path / "run.log"
    checkout = tmp_path / "helper-checkout"
    result = run_bootstrap_script(
        tmp_path,
        f"""
        HELPER_TOOLS_REPO_URL=https://example.invalid/helpers.git
        HELPER_TOOLS_REPO_BRANCH=test-branch
        HELPER_TOOLS_REPO_DIR={shlex.quote(str(checkout))}
        clone_or_update_helper_tools_repo
        """,
        env={"RUN_LOG": run_log.as_posix()},
        pre_source=f"""
        git_clone() {{
          printf 'git_clone %s\\n' "$*" >> "{run_log}"
          mkdir -p "${{@: -1}}/.git"
        }}
        git_fetch() {{
          printf 'git_fetch %s\\n' "$*" >> "{run_log}"
        }}
        git_reset() {{
          printf 'git_reset %s\\n' "$*" >> "{run_log}"
        }}
        git_sparse_set() {{
          printf 'git_sparse_set %s\\n' "$*" >> "{run_log}"
        }}
        """,
    )

    assert result.returncode == 0, result.stderr
    log_lines = run_log.read_text().splitlines()
    assert log_lines[0].startswith("git_clone --branch test-branch"), log_lines
    assert any(line.startswith("git_sparse_set --skip-checks") for line in log_lines), (
        log_lines
    )
    sparse_line = next(line for line in log_lines if line.startswith("git_sparse_set "))
    assert "agents" in shlex.split(sparse_line), sparse_line
    assert not any(line.startswith("git_fetch ") for line in log_lines), log_lines
    assert not any(line.startswith("git_reset ") for line in log_lines), log_lines


def test_install_helper_script_uses_fs_install_adapter_override(
    tmp_path: Path,
) -> None:
    """install_helper_script calls the filesystem adapter for install work."""
    helper_checkout = tmp_path / "helpers"
    source = helper_checkout / "mock-helper"
    destination = tmp_path / "home" / ".local" / "bin" / "mock-helper"
    run_log = tmp_path / "run.log"
    helper_checkout.mkdir()
    source.write_text("#!/usr/bin/env bash\nexit 0\n")
    result = run_bootstrap_script(
        tmp_path,
        f"""
        HELPER_TOOLS_REPO_DIR={shlex.quote(str(helper_checkout))}
        install_helper_script mock-helper {shlex.quote(str(destination))}
        """,
        env={"RUN_LOG": run_log.as_posix()},
        pre_source=f"""
        fs_install() {{
          printf 'fs_install %s\\n' "$*" >> "{run_log}"
        }}
        """,
    )

    assert result.returncode == 0, result.stderr
    assert run_log.read_text().splitlines() == [
        f"fs_install -d {destination.parent}",
        f"fs_install -m 0755 {source} {destination}",
    ]


def test_build_selected_tools_adds_ai_tooling_when_enabled(
    tmp_path: Path,
) -> None:
    """build_selected_tools includes get-ai-tooling when WITH_AI_TOOLING=1."""
    result = run_bootstrap_script(
        tmp_path,
        """
        build_selected_tools
        printf '%s\\n' "${SELECTED_TOOLS[@]}"
        """,
        env={"WITH_AI_TOOLING": "1"},
    )

    assert result.returncode == 0, result.stderr
    assert "get-ai-tooling" in result.stdout.splitlines(), result.stdout


def test_build_selected_tools_omits_ai_tooling_by_default(tmp_path: Path) -> None:
    """build_selected_tools omits get-ai-tooling when WITH_AI_TOOLING is unset."""
    result = run_bootstrap_script(
        tmp_path,
        """
        build_selected_tools
        printf '%s\\n' "${SELECTED_TOOLS[@]}"
        """,
    )

    assert result.returncode == 0, result.stderr
    assert "get-ai-tooling" not in result.stdout.splitlines(), result.stdout
