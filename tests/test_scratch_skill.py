"""Contract tests for the repository scratch-sidecar skill.

The scratch skill defines a filesystem boundary and a reviewed deletion
procedure in prose. These tests pin the concrete sidecar paths, manifest
schema, retention rules, provenance requirements, and cleanup order so later
edits cannot silently weaken that contract.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from hypothesis import given, settings, strategies as st
import pytest
import yaml

from scratch_skill_support import (
    LAYOUT_PATH,
    REPO_ROOT,
    SKILL_PATH,
    SKILL_ROOT,
    clean_environment,
    make_linked_worktree,
    probe_root,
    root_assignment,
    shell_commands,
)


INTERFACE_PATH = SKILL_ROOT / "agents" / "openai.yaml"
USERS_GUIDE_PATH = REPO_ROOT / "docs" / "users-guide.md"
MIGRATION_GUIDE_PATH = REPO_ROOT / "docs" / "v0-3-0-migration-guide.md"
DEVELOPERS_GUIDE_PATH = REPO_ROOT / "docs" / "developers-guide.md"

REQUIRED_MANIFEST_FIELDS = {
    "schema_version",
    "owner",
    "purpose",
    "source_repository",
    "created_at",
    "retention",
    "reproducible",
}
OPTIONAL_MANIFEST_FIELDS = {
    "expires_at",
    "related_pull_requests",
    "related_issues",
    "provenance",
}
RETENTION_VALUES = {"active", "recovery", "evidence", "experiment", "cache"}
CATEGORY_RETENTION = {
    "active": "active",
    "recovery": "recovery",
    "evidence": "evidence",
    "experiments": "experiment",
    "cache": "cache",
}
PROVENANCE_FIELDS = {"source_ref", "source_commit", "capture", "verification"}
RFC3339_UTC_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)"
)
#: The subcommands `git scratch` offers; all but `inventory` accept `--root`.
SUBCOMMANDS = {"create", "migrate", "update", "inventory", "audit", "clean"}


def _read(path: Path) -> str:
    """Read one scratch-sidecar contract document."""
    return path.read_text(encoding="utf-8")


def _normalize(markdown: str) -> str:
    """Collapse Markdown line wrapping before checking prose requirements."""
    return " ".join(markdown.split())


def _frontmatter_and_body() -> tuple[dict[str, object], str]:
    """Return the scratch skill's parsed frontmatter and body."""
    content = _read(SKILL_PATH)
    assert content.startswith("---\n"), "the scratch skill must open with frontmatter"
    _, frontmatter, body = content.split("---", maxsplit=2)
    parsed = yaml.safe_load(frontmatter)
    assert isinstance(parsed, dict), "the scratch skill frontmatter must be a mapping"
    return parsed, body


def _manifest_example() -> dict[str, object]:
    """Parse the authoritative ``scratch.toml`` example."""
    match = re.search(r"```toml\n(?P<example>.*?)```", _read(LAYOUT_PATH), re.DOTALL)
    assert match, "the layout contract must contain a scratch.toml example"
    return tomllib.loads(match.group("example"))


def _assert_rfc3339_utc(value: object, field: str) -> None:
    """Require one manifest timestamp to use the documented UTC wire format."""
    assert isinstance(value, str), f"{field} must be a string"
    assert RFC3339_UTC_PATTERN.fullmatch(value), (
        f"{field} must use the RFC 3339 UTC form YYYY-MM-DDTHH:MM:SS[.fraction]Z"
    )
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is timezone.utc, f"{field} must carry UTC timezone data"


def _assert_recovery_provenance(manifest: dict[str, object]) -> None:
    """Apply the schema's conditional provenance requirement."""
    if manifest["retention"] != "recovery":
        return

    provenance = manifest.get("provenance")
    assert isinstance(provenance, dict), "recovery material must have provenance"
    assert set(provenance) <= PROVENANCE_FIELDS, (
        "recovery provenance must use the documented structured fields"
    )
    value = provenance.get("verification")
    assert isinstance(value, str) and value.strip(), (
        "recovery provenance.verification must be a non-empty string"
    )


def _assert_complete_manifest(manifest: dict[str, object], category: str) -> None:
    """Validate the published example as a task in one sidecar category."""
    fields = set(manifest)
    assert REQUIRED_MANIFEST_FIELDS <= fields, "every required field must be present"
    assert fields <= REQUIRED_MANIFEST_FIELDS | OPTIONAL_MANIFEST_FIELDS, (
        "the manifest must not carry undocumented fields"
    )
    assert type(manifest["schema_version"]) is int
    assert manifest["schema_version"] == 1
    for field in ("owner", "purpose", "source_repository"):
        assert isinstance(manifest[field], str) and manifest[field].strip(), (
            f"{field} must be a non-empty string"
        )
    _assert_rfc3339_utc(manifest["created_at"], "created_at")
    if "expires_at" in manifest:
        _assert_rfc3339_utc(manifest["expires_at"], "expires_at")
    assert manifest["retention"] in RETENTION_VALUES
    assert manifest["retention"] == CATEGORY_RETENTION[category], (
        f"{category} tasks must match CATEGORY_RETENTION"
    )
    assert type(manifest["reproducible"]) is bool
    for field in ("related_pull_requests", "related_issues"):
        if field not in manifest:
            continue
        assert isinstance(manifest[field], list) and all(
            type(identifier) is int for identifier in manifest[field]
        ), f"{field} must be a list of integer identifiers"
    _assert_recovery_provenance(manifest)


def test_scratch_discovery_advertises_the_complete_lifecycle() -> None:
    """Discovery exposes creation, audit, migration, retirement, and boundaries."""
    frontmatter, _ = _frontmatter_and_body()
    description = frontmatter.get("description")

    assert frontmatter.get("name") == "scratch", "discovery must use the scratch name"
    assert isinstance(description, str), "the scratch skill must declare a description"
    normalized = " ".join(description.split())
    assert len(normalized) <= 120, "the description must fit Codex discovery"
    for term in ("Create", "audit", "migrate", "retire", "worktrees", "temporary"):
        assert term in normalized, f"discovery must advertise {term!r}"


def test_scratch_interface_routes_audit_requests_to_the_skill() -> None:
    """OpenAI interface metadata exposes the audit-capable discovery name."""
    interface = yaml.safe_load(_read(INTERFACE_PATH))

    assert isinstance(interface, dict), "the scratch interface metadata must be a mapping"
    prompt = interface["interface"]["default_prompt"]
    assert "$scratch" in prompt, "the interface prompt must invoke the scratch skill"
    assert "audit" in prompt, "the interface prompt must advertise audit requests"


def test_sidecars_keep_worktrees_scratch_categories_and_system_temp_separate() -> None:
    """Placement rules preserve the worktree, scratch, and temporary boundaries."""
    _, skill = _frontmatter_and_body()
    layout = _read(LAYOUT_PATH)

    assert "<repository>.worktrees/" in skill
    for category in ("experiments", "recovery", "evidence", "cache"):
        assert f"<repository>.scratch/{category}/" in skill
    for category in ("active", "recovery", "evidence", "experiments", "cache"):
        assert f"|-- {category}/" in layout or f"`-- {category}/" in layout
    assert "system temporary directory" in " ".join(skill.split()), (
        "session-only data must be sent to the system temporary directory"
    )


def test_manifest_example_is_a_complete_recovery_task(tmp_path: Path) -> None:
    """The example parses as the documented recovery task in a real sidecar."""
    task_dir = tmp_path / "Example.scratch" / "recovery" / "pr-123-rebase"
    task_dir.mkdir(parents=True)
    manifest_path = task_dir / "scratch.toml"
    example = re.search(r"```toml\n(?P<example>.*?)```", _read(LAYOUT_PATH), re.DOTALL)

    assert example, "the layout contract must contain a scratch.toml example"
    manifest_path.write_text(example.group("example"), encoding="utf-8")
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    _assert_complete_manifest(manifest, task_dir.parent.name)


def test_manifest_rejects_a_category_retention_mismatch() -> None:
    """A cache retention value cannot describe a recovery task directory."""
    manifest = _manifest_example()
    manifest["retention"] = "cache"

    with pytest.raises(AssertionError, match="CATEGORY_RETENTION"):
        _assert_complete_manifest(manifest, "recovery")


def test_non_recovery_manifest_may_omit_unneeded_provenance() -> None:
    """A cache task without provenance satisfies the complete manifest contract."""
    manifest = _manifest_example()
    manifest["retention"] = "cache"
    manifest["reproducible"] = True
    manifest.pop("provenance")

    _assert_complete_manifest(manifest, "cache")


def test_recovery_manifest_requires_provenance() -> None:
    """Removing ``[provenance]`` from a recovery task violates the contract."""
    manifest = _manifest_example()
    manifest.pop("provenance")

    with pytest.raises(AssertionError, match="recovery material must have provenance"):
        _assert_complete_manifest(manifest, "recovery")


@pytest.mark.parametrize("verification", [None, "", " "])
def test_recovery_manifest_requires_a_verification(verification: str | None) -> None:
    """A missing, empty or blank ``verification`` violates the contract."""
    manifest = _manifest_example()
    provenance = manifest["provenance"]
    if verification is None:
        del provenance["verification"]
    else:
        provenance["verification"] = verification

    with pytest.raises(AssertionError, match="recovery provenance.verification"):
        _assert_complete_manifest(manifest, "recovery")


def test_recovery_manifest_rejects_an_undocumented_provenance_key() -> None:
    """The published manifest uses only the documented provenance fields."""
    manifest = _manifest_example()
    manifest["provenance"]["unexpected"] = "x"

    with pytest.raises(AssertionError, match="documented structured fields"):
        _assert_complete_manifest(manifest, "recovery")


def test_recovery_manifest_needs_only_a_verification() -> None:
    """``source_ref``, ``source_commit`` and ``capture`` are optional."""
    manifest = _manifest_example()
    manifest["provenance"] = {"verification": "bundle lists the source commit"}

    _assert_complete_manifest(manifest, "recovery")


@pytest.mark.parametrize(
    "value",
    [
        "2026-09-20T12:00:00Z",
        "2026-09-20T12:00:00.123456Z",
        "2026-09-20T12:00:00.123456+00:00",
    ],
)
def test_manifest_timestamps_accept_rfc3339_utc(value: str) -> None:
    """Whole and fractional-second UTC timestamps satisfy the wire format."""
    _assert_rfc3339_utc(value, "created_at")


@pytest.mark.parametrize(
    "value",
    [
        "2026-09-20Z",
        "20260920T120000Z",
        "2026-09-20 12:00:00Z",
        "2026-09-20T12:00Z",
        "2026-09-20T12:00:00+01:00",
        "2026-09-20T12:00:00.Z",
    ],
)
def test_manifest_timestamps_reject_other_iso8601_forms(value: str) -> None:
    """Forms that ``fromisoformat`` may accept still violate RFC 3339 UTC."""
    with pytest.raises(AssertionError, match="RFC 3339 UTC form"):
        _assert_rfc3339_utc(value, "created_at")


@settings(max_examples=200, deadline=None)
@given(
    moment=st.datetimes(),
    fraction=st.text(alphabet="0123456789", max_size=9),
    suffix=st.one_of(
        st.sampled_from(["Z", "+00:00", "-00:00"]),
        st.builds(
            "{}{:02d}:{:02d}".format,
            st.sampled_from("+-"),
            st.integers(0, 23),
            st.integers(0, 59),
        ),
    ),
)
def test_manifest_timestamps_accept_only_a_zero_utc_offset(
    moment: datetime, fraction: str, suffix: str
) -> None:
    """Any fraction is allowed; of all offsets only ``Z`` and ``+00:00`` are."""
    value = moment.replace(microsecond=0).isoformat()
    value += (f".{fraction}" if fraction else "") + suffix

    if suffix in {"Z", "+00:00"}:
        _assert_rfc3339_utc(value, "created_at")
    else:
        with pytest.raises(AssertionError, match="RFC 3339 UTC form"):
            _assert_rfc3339_utc(value, "created_at")


def test_manifest_contract_names_required_optional_and_conditional_rules() -> None:
    """The prose retains the schema boundaries that the parsed example exercises."""
    layout = _normalize(_read(LAYOUT_PATH))
    retention_start = layout.index("Allowed retention values are")
    retention_end = layout.index("The value should agree with the parent category.")
    retention_clause = layout[retention_start:retention_end]

    assert RETENTION_VALUES <= set(re.findall(r"`([^`]+)`", retention_clause))
    assert "Required fields are `schema_version`, `owner`, `purpose`, " in layout
    assert "The optional fields are `expires_at`, `related_pull_requests`, " in layout
    assert 'For `retention = "recovery"`, the structured `[provenance]` table ' in layout
    assert "is required and its `verification` field must be a non-empty string." in layout
    assert "For non-recovery material, `provenance` may be omitted when no " in layout
    assert "source-specific provenance is needed." in layout
    assert "Reproducible data should name the command or source needed to rebuild it." in layout


def _paragraph(opening: str) -> str:
    """Return the layout contract's one paragraph that starts with ``opening``."""
    paragraphs = [_normalize(block) for block in _read(LAYOUT_PATH).split("\n\n")]
    matches = [block for block in paragraphs if block.startswith(opening)]
    assert len(matches) == 1, f"the contract needs one paragraph opening {opening!r}"
    return matches[0]


def test_manifest_contract_states_the_timestamp_and_provenance_rules() -> None:
    """The rules the parsed checks assume are the ones the contract states."""
    fields = _paragraph("Required fields are")
    assert "UTC timestamps, ending in `Z` or `+00:00`;" in fields, (
        "the field rules must say how a UTC timestamp ends"
    )
    recovery = _paragraph('For `retention = "recovery"`')
    optional = "The `source_ref`, `source_commit` and `capture` fields are optional."
    assert optional in recovery, "the recovery rules must list the optional fields"


def test_retention_and_cleanup_preserve_owned_and_unique_recovery_data() -> None:
    """Deletion decisions check safety before expiry and require exact approval."""
    _, skill = _frontmatter_and_body()
    layout = _read(LAYOUT_PATH)

    ordered_checks = ("**Ownership:**", "**Classification:**", "**Uniqueness:**", "**Expiry:**")
    positions = [layout.index(check) for check in ordered_checks]
    assert positions == sorted(positions), "retention checks must protect ownership before expiry"
    assert "Detect processes whose current directory, open workspace or watcher" in skill
    assert "Inspect Git repositories and recovery artefacts for unpublished or unique" in skill
    assert "Produce an exact dry-run list with path, category, size and deletion reason." in skill
    assert "without explicit authorization\nfor those exact recovery items" in skill


def test_guides_keep_the_sidecar_migration_and_cleanup_contract_visible() -> None:
    """User, migration, and developer guides retain the published boundary."""
    users_guide = _normalize(_read(USERS_GUIDE_PATH))
    migration_guide = _normalize(_read(MIGRATION_GUIDE_PATH))
    developers_guide = _normalize(_read(DEVELOPERS_GUIDE_PATH))

    for required in (
        "ownership and process state",
        "unpublished or unique work",
        "exact dry-run inventory",
        "each recovery item to delete",
    ):
        assert required in users_guide, f"users' cleanup guidance must retain {required!r}"
    for required in ("<repository>.scratch", "<repository>.worktrees", "Migrating a flat projects directory"):
        assert required in migration_guide, f"migration guide must retain {required!r}"
    for required in (
        "primary checkout",
        "<repository>.worktrees",
        "<repository>.scratch",
        "system temporary directory",
        "scratch layout contract",
    ):
        assert required in developers_guide, f"developers' guide must retain {required!r}"


def test_every_shown_command_names_the_sidecar() -> None:
    """A linked worktree's default root is wrong, so examples pass ``--root``."""
    commands = [line for line in shell_commands() if line.startswith("git scratch ")]

    shown = {line.split()[2] for line in commands}
    assert {"create", "update", "audit"} <= shown, (
        "the shell block must show create, update and audit"
    )
    for command in commands:
        assert command.split()[2] in SUBCOMMANDS, command
        assert '--root "$root"' in command, command
    _, skill = _frontmatter_and_body()
    for inline in re.findall(r"`git scratch ([^`]+)`", _normalize(skill)):
        name = inline.split()[0]
        assert name in SUBCOMMANDS, inline
        if name in {"audit", "clean", "migrate"}:
            assert '--root "$root"' in inline, inline
    warning = "with the wrong root an empty audit looks like a clean one"
    assert warning in _normalize(skill), "the skill must warn about the wrong root"


def _documented_root_case(tmp_path: Path, name: str, *, bare: bool) -> None:
    """Require the documented lines to name the first entry's sidecar."""
    home = tmp_path / "home"
    home.mkdir()
    env = clean_environment(home)
    main = tmp_path / "My Projects" / name
    linked = tmp_path / "My Projects" / f"{name}.worktrees" / "topic"
    make_linked_worktree(main, linked, env=env, bare=bare)

    for shell in ("bash", "zsh"):
        if shutil.which(shell) is None:
            continue
        found = probe_root(linked, env, shell)
        assert found.returncode == 0, f"{shell} must run the lines\n{found.stderr}"
        assert found.stdout == f"{main}.scratch", (
            f"{shell} must select the sidecar beside the first worktree entry"
        )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
@pytest.mark.parametrize(
    ("name", "bare"),
    [
        ("Example", False),
        ("My Example", False),
        ("Example\nTwo", False),
        ("Example.git", True),
    ],
)
def test_the_documented_root_follows_the_first_worktree_entry(
    tmp_path: Path, name: str, bare: bool
) -> None:
    """The lines name a sidecar beside the first entry Git lists.

    For a bare repository that entry is not a checkout and the sidecar keeps its
    ``.git`` suffix, which is why the text says to check the name.
    """
    _documented_root_case(tmp_path, name, bare=bare)
    _, skill = _frontmatter_and_body()
    assert "check the name if that entry is a bare repository" in _normalize(skill), (
        "the skill must warn about a bare first entry"
    )


_AWKWARD = st.sampled_from(" \n\t.-'$*é漢") | st.characters(
    exclude_characters="\0/", exclude_categories=["Cs"]
)
_NAMES = st.text(_AWKWARD, min_size=1, max_size=12).filter(
    lambda name: name.lower() not in {".", "..", ".git"}
)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
@settings(max_examples=20, deadline=None)
@given(names=st.lists(_NAMES, min_size=1, max_size=4, unique=True))
def test_the_documented_root_keeps_every_character_of_a_path(
    names: list[str],
) -> None:
    """Whatever a checkout is called, its sidecar is that path and ``.scratch``."""
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary).resolve()
        env = clean_environment(base)
        checkouts = [base / str(index) / name for index, name in enumerate(names)]
        for checkout in checkouts:
            subprocess.run(["git", "init", "-q", str(checkout)], check=True, env=env)
        script = (
            f'for path do (cd "$path" || exit 1\n{root_assignment()}\n'
            'printf "%s\\0" "$root") || exit 1; done'
        )

        found = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", script, "bash", *checkouts],
            cwd=base,
            env=env,
            check=True,
            capture_output=True,
            timeout=60,
        ).stdout

    expected = [os.fsencode(f"{checkout}.scratch") for checkout in checkouts]
    assert found.split(b"\0") == [*expected, b""], (
        f"each sidecar must keep its checkout's whole path: {names!r}"
    )


@pytest.mark.skipif(
    not Path("/proc/self/task").is_dir() or shutil.which("git") is None,
    reason="git and Linux procfs are required",
)
def test_the_documented_root_leaves_no_child_process(tmp_path: Path) -> None:
    """A command run next must not inherit a child it cannot inspect.

    A shell replaces itself with its last command, which would then own any
    process the ``$root`` lines had left behind, and ``git scratch`` refuses
    for a process it cannot inspect.
    """
    env = clean_environment(tmp_path)
    main = tmp_path / "Example"
    make_linked_worktree(main, tmp_path / "linked", env=env)

    found = subprocess.run(
        ["bash", "-c", f"{root_assignment()}\nexec cat /proc/$$/task/$$/children"],
        cwd=main,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert found.stdout.split() == [], "the lines must wait for all they start"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_repository_variables_do_not_reach_the_temporary_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller's index or common directory must not leak into the fixtures."""
    index = tmp_path / "hostile-index"
    index.write_bytes(b"not an index")
    monkeypatch.setenv("GIT_INDEX_FILE", str(index))
    monkeypatch.setenv("GIT_COMMON_DIR", str(tmp_path / "nowhere"))

    _documented_root_case(tmp_path, "Example", bare=False)

    assert index.read_bytes() == b"not an index", "the caller's index must be untouched"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_the_documented_root_fails_outside_a_repository(
    tmp_path: Path, shell: str
) -> None:
    """Outside a repository the lines stop instead of naming ``.scratch``."""
    if shutil.which(shell) is None:
        pytest.skip(f"{shell} is not installed")
    env = clean_environment(tmp_path) | {"GIT_CEILING_DIRECTORIES": str(tmp_path)}
    outside = tmp_path / "outside"
    outside.mkdir()

    found = probe_root(outside, env, shell)

    assert found.returncode != 0, "the lines must fail outside a repository"
    assert found.stdout == "", "no sidecar may be named outside a repository"
    assert "not in a Git repository" in found.stderr, "the failure must say why"


def test_removal_by_hand_defers_to_the_unmount_procedure() -> None:
    """Mounts are cleared first, by the git-donkey guide's procedure."""
    _, skill = _frontmatter_and_body()
    prose = _normalize(skill)

    assert "unmount every mount inside it" in prose, (
        "removal by hand must unmount first"
    )
    assert "docs/users-guide.md#retiring-a-task-that-holds-links" in prose, (
        "removal by hand must link git-donkey's procedure"
    )
    assert "findmnt" not in prose, "Refer to the procedure instead of copying it"


def test_hosts_without_the_command_have_a_manual_fallback() -> None:
    """The fallback says how to tell, and keeps the authorization rules."""
    layout = _normalize(_read(LAYOUT_PATH))

    assert "## Hosts without a current `git scratch`" in layout, (
        "the contract must have a fallback section"
    )
    assert "git scratch update --help" in layout, (
        "the fallback must say how to tell a current command"
    )
    assert "write the manifest above by hand" in layout, (
        "the fallback must give the manual way to create a task"
    )
    assert "follow the same review and authorization rules" in layout, (
        "the fallback must keep the authorization rules"
    )
    fallback = _paragraph("The command is current when")
    assert "with `expires_at` 48 hours ahead" in fallback, (
        "a hand-made task must expire after 48 hours"
    )
    assert "Edit the manifest by hand to renew it." in fallback, (
        "the fallback must say how to renew a hand-made task"
    )
    held = (
        "or one while a same-user process cannot be inspected and has no "
        "`--reviewed-pid`."
    )
    assert held in fallback, "an older update's refusal must be described"
