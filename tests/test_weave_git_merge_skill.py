"""Contract tests for the Weave Git merge skill's documentation.

Behavioural coverage of the procedures these documents describe lives in
`test_weave_git_merge_procedures.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from skill_contract_support import normalize

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = REPO_ROOT / "skills" / "weave-git-merge"
SKILL_PATH = SKILL_ROOT / "SKILL.md"
BEHAVIOUR_PATH = SKILL_ROOT / "references" / "behaviour.md"
AGENT_METADATA_PATH = SKILL_ROOT / "agents" / "openai.yaml"
REBASE_SKILL_PATH = REPO_ROOT / "skills" / "rebase" / "SKILL.md"


def _read(path: Path) -> str:
    """Read one repository contract file."""
    return path.read_text(encoding="utf-8")


def _prose(text: str) -> str:
    """Collapse whitespace through the shared skill-contract helper."""
    return normalize(text)


def _mapping(document: str) -> dict[str, object]:
    """Parse a YAML document and require a mapping root."""
    parsed = yaml.safe_load(document)
    assert isinstance(parsed, dict), "expected a YAML mapping"
    return parsed


def _skill_frontmatter() -> tuple[dict[str, object], str]:
    """Return the Weave skill frontmatter and body."""
    content = _read(SKILL_PATH)
    assert content.startswith("---\n"), (
        "the Weave skill must open with the YAML frontmatter delimiter, "
        "with no leading prose"
    )
    parts = content.split("---", maxsplit=2)
    assert len(parts) == 3, "the Weave skill must have YAML frontmatter"
    body = parts[2]
    assert body.lstrip("\n").startswith("# Use Weave with Git\n"), (
        "the level-1 title must immediately follow the closing frontmatter delimiter"
    )
    return _mapping(parts[1]), body


def test_skill_discovery_metadata_describes_corruption_recovery() -> None:
    """Discovery metadata exposes the skill and its recovery purpose."""
    frontmatter, _ = _skill_frontmatter()
    description = frontmatter.get("description")

    assert frontmatter.get("name") == "weave-git-merge", (
        "the skill name must match its directory so discovery resolves it"
    )
    assert isinstance(description, str), "the skill must declare a description"
    assert "verify clean results" in _prose(description), (
        "discovery must advertise silent-corruption detection"
    )
    assert "bypass it safely" in _prose(description), (
        "discovery must advertise the safe bypass route"
    )

    metadata = _mapping(_read(AGENT_METADATA_PATH))
    interface = metadata.get("interface")
    assert isinstance(interface, dict), "agent metadata must define interface"
    assert interface.get("display_name") == "Weave Git Merge", (
        "the OpenAI agent definition must expose the skill display name"
    )
    assert "$weave-git-merge" in str(interface.get("default_prompt")), (
        "the default prompt must invoke the weave-git-merge skill"
    )


def test_skill_requires_structural_checks_before_continue() -> None:
    """The workflow catches malformed output before Git records it."""
    _, skill = _skill_frontmatter()

    assert "python -m py_compile path/to/file.py" in _prose(skill), (
        "the workflow must show a per-file structural parse check"
    )
    assert "set -o pipefail" in _prose(skill), (
        "the piped check must fail when the producing command fails"
    )
    assert "ast.parse(sys.stdin.read())" in _prose(skill), (
        "the workflow must parse an index stage without touching the worktree"
    )
    assert "before `git add` or `git rebase --continue`" in _prose(skill), (
        "the check must be mandated before Git records the resolution"
    )


def test_skill_declares_bash_as_the_shell_for_every_example() -> None:
    """Bash-only syntax is covered by an explicit shell requirement."""
    _, skill = _skill_frontmatter()

    assert "Every shell example below requires Bash." in _prose(skill), (
        "the skill must state that its shell examples require Bash"
    )
    requirement, _, remainder = skill.partition(
        "Every shell example below requires Bash."
    )
    assert "```" not in requirement, (
        "the Bash requirement must precede every command block it governs"
    )
    assert "`set -o pipefail`" in _prose(remainder), (
        "the requirement must call out the Bash-only stage-validation option"
    )

    fences = [line for line in skill.splitlines() if line.startswith("```")]
    opening_fences = fences[::2]
    assert opening_fences, "the skill must contain fenced command blocks"
    assert all(fence == "```bash" for fence in opening_fences), (
        f"every command fence must be labelled bash, found {sorted(set(opening_fences))}"
    )


def test_skill_preserves_all_three_stage_inspection_commands() -> None:
    """The workflow keeps non-mutating inspection for every index stage."""
    _, skill = _skill_frontmatter()

    for stage in (1, 2, 3):
        assert f"git show :{stage}:path/to/file.py" in skill, (
            f"index stage {stage} must have a non-mutating inspection command"
        )
    assert (
        "stage 2 can\nalready contain an earlier silently corrupted replay"
    ) in skill, "the workflow must warn that stage 2 is not a trusted baseline"


def test_skill_guards_each_commit_in_a_multi_commit_rebase() -> None:
    """The workflow prevents an early clean corruption from cascading."""
    _, skill = _skill_frontmatter()

    assert "## Guard every replayed commit" in _prose(skill), (
        "the workflow must cover multi-commit rebases explicitly"
    )
    assert "FLOOR='python -m compileall -q -f path/to/package'" in skill, (
        "each replayed Python commit must have an executable structural floor"
    )
    assert "FLOOR='cargo check --workspace'" in skill, (
        "Rust replay guidance must name cargo check as the honest workspace gate"
    )
    assert 'GATE="$FLOOR && make check-fmt lint test"' in skill, (
        "the structural floor must sit inside the full gate, not replace it"
    )
    assert "git rebase --exec '" not in skill, (
        "no example may run a per-replay guard without the review stop"
    )
    assert "`rustfmt` is a useful parser-level tripwire" in _prose(skill), (
        "the Rust guidance must distinguish parsing from type correctness"
    )
    assert (
        "Do not rely solely on the full test suite after the final commit" in skill
    ), "the workflow must reject end-of-rebase-only validation"
    assert (
        "Run a per-replay guard directly only on commits trusted to execute as the "
        "local user" in _prose(skill)
    ), (
        "`--exec` runs a replayed commit's build scripts as the local user, so "
        "direct execution must be limited to trusted commits"
    )
    assert "keep the same per-replay gate and review stop" in _prose(skill), (
        "an untrusted replay must keep its gate and run isolated, not drop it"
    )
    assert "for an untrusted branch, omit `--exec`" not in _prose(skill), (
        "omitting the gate lets an unchecked replay feed the next one"
    )


def test_skill_bypasses_ambient_weave_for_unattended_long_rebases() -> None:
    """Ambient global configuration is not treated as repository consent."""
    _, skill = _skill_frontmatter()

    assert "ambient selection is not repository consent" in _prose(skill), (
        "the policy must distinguish ambient configuration from repository opt-in"
    )
    assert "bypass Weave up front" in _prose(skill), (
        "unattended long replays must default to the built-in merge machinery"
    )
    assert "repository explicitly opts in through tracked attributes" in _prose(
        skill
    ), "tracked attributes must remain an explicit repository policy boundary"
    assert "-c merge.conflictStyle=zdiff3" in _prose(skill), (
        "the built-in fallback must use the expected zdiff3 conflict style"
    )
    assert "primary checkout as a read-only coordination anchor" in _prose(skill), (
        "automation must not use the primary checkout as a rebase scratch surface"
    )


def test_skill_binds_rebase_evidence_to_candidate_identity() -> None:
    """History rewrites invalidate acceptance evidence for the old candidate."""
    _, skill = _skill_frontmatter()

    for variable in ("OLD_HEAD", "TARGET", "MERGE_BASE"):
        assert f"{variable}=$(git" in skill, (
            f"the workflow must record {variable} before rewriting history"
        )
    assert "evidence tied to `OLD_HEAD` is stale for acceptance" in _prose(skill), (
        "old gate and review evidence must not authorize the replayed candidate"
    )
    assert "rerun the candidate-bound checks" in _prose(skill), (
        "the new candidate must receive fresh acceptance checks"
    )


def test_skill_reads_driver_stderr_and_supports_event_capture() -> None:
    """Clean auto-resolution output is retained as evidence, not discarded."""
    _, skill = _skill_frontmatter()

    assert "Never discard driver stderr" in _prose(skill), (
        "driver diagnostics must survive the Git operation"
    )
    assert "weave: 5 entities auto-resolved (conflict confidence)" in _prose(skill), (
        "the known auto-resolution signal must be named explicitly"
    )
    assert "|| true" not in _prose(skill), (
        "driver-evidence parsing must fail closed rather than masking a failed "
        "capture or an unreadable stderr file as a quiet success"
    )
    assert "2> >(" not in _prose(skill), (
        "stderr capture must use a checked redirection, not process "
        "substitution whose exit status is invisible to the caller"
    )
    assert "WEAVE_EVENT=1" in _prose(skill), (
        "supported Weave versions must expose one structured event per merge"
    )
    assert "weave-event:" in _prose(skill), (
        "the structured stderr prefix must be documented for log parsing"
    )
    assert "grep -E 'auto-resolved|^weave-warning: |^weave-event: '" in _prose(skill), (
        "the evidence parse must include the 0.5.x warning channel; a clean "
        "merge with warnings is a real state the receipt has to show"
    )
    assert "command-scoped" in _prose(skill), (
        "observability overrides must not leak across the agent session"
    )
    assert "weave explain path/to/file.ts" in _prose(skill), (
        "conflict inspection must name the 0.5.x per-entity explain command"
    )
    assert "`refused_by:`" in _prose(skill), (
        "the marker line that names the refusing guard must be documented"
    )


def test_skill_describes_the_v071_managed_user_wide_estate_baseline() -> None:
    """The skill states managed user-wide enrolment and how to verify a host."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)

    assert "## Know the estate baseline" in prose, (
        "the skill must describe the deployment baseline it assumes"
    )
    assert "`WEAVE_EVENT=1 '<home>/.cargo/bin/weave-driver' %O %A %B %L %P`" in skill, (
        "the registered driver command must be quoted exactly"
    )
    assert "Registration defines `merge.weave` and does not select it" in prose, (
        "registration must be distinguished from attribute-based activation"
    )
    assert "managed, marker-delimited block in the global Git attributes file" in prose, (
        "the managed global attributes block must be named as the selector"
    )
    assert "selects `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default" in prose, (
        "the default enrolled extensions must be documented"
    )
    for extension in ("`rs`", "`py`", "`ts`", "`tsx`"):
        assert extension in prose, f"default enrolment must name {extension}"
    assert "refuses data, Markdown, and lock-file extensions" in prose, (
        "the refused categories must be documented"
    )
    for extension in ("`csv`", "`json`", "`lock`", "`markdown`", "`toml`", "`yaml`"):
        assert extension in prose, f"the refused set must name {extension}"
    assert "Provisioning owns only its managed block" in prose, (
        "block ownership must not imply control of the whole attributes file"
    )
    assert (
        "`merge: weave` for enrolled Rust, Python, TypeScript, and TSX paths" in prose
    ), "the host check must require the managed defaults to resolve"
    assert "A repository's own reviewed attribute rule" in prose, (
        "reviewed repository enrolment must be distinguished from a host fault"
    )
    assert "are deliberate enrolment rather than host faults" in prose, (
        "reviewed opt-ins and requested dogfooding must not be host failures"
    )
    assert "type -a weave weave-driver" in prose, (
        "PATH shadowing must be checked before trusting a version"
    )
    assert (
        "git config --show-origin --show-scope --get-all merge.weave.driver"
        in prose
    ), "the effective driver must be inspected with its scope and origin"
    assert "do not run `weave setup --global`" in prose, (
        "the baseline prohibits writes outside managed enrolment"
    )
    assert (
        "write `merge.weave.driver` to the repository's local Git config" in prose
    ), "per-repository setup replaces the managed registration locally"
    assert "`git config --show-origin --get merge.weave.driver`" in prose, (
        "the effective driver must be checked after any per-repository setup"
    )
    assert "`merge.default` must not name `weave`" in prose, (
        "an unspecified path falls back to merge.default, so the host check "
        "must reject a Weave fallback"
    )
    assert "Any `merge.text.*` key is also a finding" in prose, (
        "every key in the text-driver section registers a custom driver"
    )
    assert "custom merge driver text lacks command line" in prose, (
        "a name-only text driver aborts rather than restoring the built-in"
    )
    assert "any other failure is a configuration read error" in prose, (
        "the probe must distinguish an absent section from a failed read"
    )
    assert "the registry minus the extensions it declines at the source" in prose, (
        "the setup prohibition must subtract the declined extensions from the "
        "registry-derived claim"
    )
    for extension in ("`.hs`", "`.vue`", "`.erb`", "`.svelte*`"):
        assert extension in prose, f"the declined set must name {extension}"
    assert "src/*.rs merge=weave" in prose, (
        "the skill must show deliberate enrolment for reviewed paths"
    )
    assert "No global attributes rule selects Weave" not in prose, (
        "the superseded repository-only baseline must not survive"
    )
    assert "Global registration alone must not select Weave" not in prose, (
        "the superseded registration-only rationale must not survive"
    )
    assert "ambient activation the deployment removed" not in prose, (
        "the superseded prohibition rationale must not survive"
    )
    assert "WEAVE_TIMEOUT" in prose and "0.5.x and later removed the watchdog" in skill, (
        "the 0.3.x-only timeout must be marked as removed rather than documented "
        "as current behaviour"
    )
    assert "WEAVE_STATS=1" in prose and "WEAVE_MAX_DUPLICATES" in skill, (
        "the 0.5.x environment switches must be documented"
    )


def test_skill_bypasses_an_opted_in_driver_with_a_command_scoped_override() -> None:
    """The sanctioned bypass replaces the driver without editing attributes."""
    _, skill = _skill_frontmatter()

    override = (
        "-c merge.weave.driver='git merge-file --zdiff3 --marker-size=%L %A %O %B'"
    )
    assert override in skill, "the driver override must be quoted exactly"
    assert "-c merge.weave.recursive=text" in _prose(skill), (
        "the recursive-merge driver must be overridden alongside the main one"
    )
    assert "Repeat the same `-c` overrides on every `git rebase --continue`" in _prose(
        skill
    ), "the override is per command, so each continue must carry it"
    assert "| Any (driver override) |" in _prose(skill), (
        "the scope matrix must offer the override as a scope-independent row"
    )
    assert "Do not confuse this with `--ours` or `--theirs`" in _prose(skill), (
        "the override must be distinguished from side-discarding options"
    )
    assert "The override also does not forward `-X` options" in _prose(skill), (
        "strategy options reach Git's merge strategy, not an external driver"
    )
    assert "which honours `-X`" in _prose(skill), (
        "paths needing native `-X` behaviour must have the attribute-level route"
    )
    assert "names the driver Git uses to build virtual ancestors" in _prose(skill), (
        "the recursive driver's role in criss-cross merges must be stated"
    )
    assert (
        "prints nothing before using the override" in _prose(skill)
    ), "the recursive `text` driver must be qualified by an absent section"


def test_skill_requires_semantic_post_operation_audit() -> None:
    """A parser or compiler cannot be the final acceptance oracle."""
    _, skill = _skill_frontmatter()

    assert "## Audit the completed operation semantically" in _prose(skill), (
        "the workflow must require an audit beyond structural gates"
    )
    assert "Target-only paths are byte-identical" in _prose(skill), (
        "target changes untouched by the branch must survive exactly"
    )
    assert "Every deletion against the target" in _prose(skill), (
        "branch-touched files must receive explicit deletion review"
    )
    assert "Look for newly repeated blocks" in _prose(skill), (
        "the audit must look for clean duplicate reconstruction"
    )
    assert 'git diff --quiet "$TARGET" HEAD -- "$path"' in skill, (
        "the target-only byte-identity rule must have an executable check"
    )
    assert "while IFS= read -r -d '' path; do" in _prose(skill), (
        "the check must bind each path from the set difference before "
        "comparing it, or an unbound `$path` would widen it to the whole tree"
    )
    assert "comm -z -13" in _prose(skill), (
        "the target-only path set must be a real set difference of the two "
        "NUL-delimited manifests"
    )
    assert "parsed, compiled, and passed tests" in _prose(skill), (
        "the workflow must retain the semantic-corruption counterexample"
    )


def test_skill_runs_weave_check_only_when_the_installed_version_supports_it() -> None:
    """Weave's checker is versioned evidence rather than an assumed command."""
    _, skill = _skill_frontmatter()

    assert "## Run Weave's own post-merge checker when supported" in _prose(skill), (
        "the workflow must make post-merge self-checking explicit"
    )
    assert "weave --version" in _prose(skill), (
        "the operation receipt must identify the CLI version"
    )
    assert "weave check --help" in _prose(skill), (
        "the workflow must feature-probe the checker before invoking it"
    )
    assert "\nweave check\n" in skill, (
        "the workflow must execute the checker on its own command line; a bare "
        "substring check would be satisfied by the `--help` probe alone"
    )
    assert "`weave_check` tool" in _prose(skill), (
        "agents using MCP must be told about the equivalent read-only tool"
    )
    assert "Neither interface replaces" in _prose(skill), (
        "Weave self-validation must not replace the independent semantic audit"
    )
    for operation_ref in (
        "`MERGE_HEAD`",
        "`REBASE_HEAD`",
        "`CHERRY_PICK_HEAD`",
        "`REVERT_HEAD`",
    ):
        assert operation_ref in _prose(skill), (
            f"the working-tree mode's scope rule must name {operation_ref}"
        )
    assert "`NOTHING WAS VERIFIED`" in _prose(skill), (
        "a stale REBASE_HEAD yields a second unchecked sentence the wrapper must catch"
    )
    assert "it cannot tell that a literal value" in _prose(skill), (
        "an OK verdict must not be read as validating values"
    )
    assert "git rev-parse -q --verify MERGE_HEAD" in _prose(skill), (
        "the scope precondition must be checked with an executable command"
    )
    assert "grep -qE 'NOTHING WAS (CHECKED|VERIFIED)' -- \"$WEAVE_CHECK_OUT\"" in _prose(
        skill
    ), (
        "the wrapper must fail closed on the upstream no-scope sentence"
    )
    assert 'exit "$CHECK_STATUS"' in skill, (
        "the wrapper must propagate the checker's own non-zero status rather "
        "than finishing on a successful printf"
    )
    assert 'PIPE_STATUSES=("${PIPESTATUS[@]}")' in skill, (
        "both pipeline statuses must be captured in one step; a plain "
        "assignment resets PIPESTATUS before the second index is read"
    )
    assert "TEE_STATUS=${PIPE_STATUSES[1]}" in _prose(skill), (
        "a failed capture must also stop the wrapper"
    )
    assert "For a rebase that did not stop, or one already completed, no mode" in (
        _prose(skill)
    ), "the checker's limit for rebases must be explicit"


def test_skill_states_that_weave_is_a_tool_not_an_autopilot() -> None:
    """The gate requirement is prominent, ahead of every command block."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)

    heading = "## Weave is a tool, not an autopilot"
    assert heading in prose, "the skill must open with the non-negotiable rule"
    section, _, _ = skill.partition(heading)[2].partition("\n## ")
    assert "```" not in section, "the rule must be stated before any command"
    assert skill.index(heading) < skill.index("## Know the estate baseline"), (
        "the rule must precede the estate baseline"
    )
    section_prose = _prose(section)
    assert "A clean Weave merge is not evidence of a correct merge" in section_prose
    assert "full commit gate" in section_prose, "the gate must be named"
    assert "before it is committed, continued, or pushed" in section_prose, (
        "the gate must precede every way of recording the result"
    )
    assert '"No conflict markers" never substitutes for the gate' in section_prose
    assert "do not patch around the failure" in section_prose, (
        "a failed gate after an auto-merge must send the work back to inspection"
    )
    assert "non-code content and for constants and literal values" in section_prose
    assert "`--no-commit`" in section_prose, (
        "the stop before recording must be arranged up front, not after Git commits"
    )
    assert "isolated checkout with no operator credentials" in section_prose, (
        "an executable gate must not run untrusted code with operator credentials"
    )


def test_skill_gates_a_rebase_before_the_branch_moves() -> None:
    """Every replayed commit passes the gate before the real branch advances."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)

    assert "### Gate a rebase before the branch moves" in prose
    section = skill.partition("### Gate a rebase before the branch moves")[2]
    section = section.partition("\n## ")[0].partition("\nRun a per-replay guard")[0]
    for command in (
        "git switch --detach",
        'REPLAY_STEP="$GATE && bash $(printf \'%q\' "$REVIEW")"',
        "git rebase --no-reschedule-failed-exec --no-update-refs \\\n"
        '  --exec "$REPLAY_STEP" --onto "$TARGET" "$BRANCH_BASE"',
        'done_list="$(git rev-parse --git-path rebase-merge)/done"',
        "review stop: the replay of $original",
        "produced no new commit",
        "git diff -U0 --no-color --no-ext-diff --no-textconv HEAD^ HEAD",
        "exit 1\nSH",
        "# At a review stop",
        'grep -qxF "$commit" "$LEDGER"',
        'git update-ref -m',
        '"refs/heads/$BRANCH" "$CANDIDATE" "$OLD_HEAD"',
        "git push --force-with-lease",
    ):
        assert command in section, f"the procedure must show {command!r}"
    section_prose = _prose(section)
    assert "`--exec` runs after Git has recorded the replayed commit" in section_prose
    assert "no commit that failed the gate is reachable from the real branch" in (
        section_prose
    ), "the guaranteed invariant must be stated"
    assert "Every replay is a review stop" in section_prose, (
        "a matching comparison cannot prove placement, so no replay may skip review"
    )


def test_skill_runs_every_rebase_example_through_the_review_step() -> None:
    """No rebase example gates a replay without stopping it for review."""
    _, skill = _skill_frontmatter()

    assert '--exec "$GATE"' not in skill, (
        "an example that runs the gate alone lets a misplaced replay feed the next"
    )
    assert skill.count('--exec "$REPLAY_STEP"') >= 4, (
        "the driver-override, stderr-capture, dogfooding, and procedure examples "
        "must all carry the review step"
    )
    guarded = re.findall(
        r"--no-reschedule-failed-exec --no-update-refs \\\n *"
        r'--exec "\$REPLAY_STEP" --onto "\$TARGET" "\$BRANCH_BASE"',
        skill,
    )
    assert len(guarded) == skill.count('--exec "$REPLAY_STEP"'), (
        "every review-step rebase must refuse rescheduling and ref updates, and "
        "replay exactly BRANCH_BASE..OLD_HEAD"
    )


def test_skill_does_not_oversell_the_operation_fingerprint() -> None:
    """The fingerprint compares state; it does not prevent a concurrent swap."""
    _, skill = _skill_frontmatter()

    assert "# Compare operation-state fingerprints around the checker." in skill
    assert "cannot swap the state" not in skill


def test_skill_requires_exclusive_worktree_ownership_and_location_checks() -> None:
    """Ownership is exclusive, and a matching comparison never proves placement."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)

    assert "exclusively owned linked worktree" in prose
    assert "not serialization" in prose, "fingerprinting must not be oversold"
    assert "A match therefore never proves placement" in prose
    assert "whether or not the comparison matched" in prose, (
        "the location-aware read is required even when the helper matches"
    )
    assert "review stop" in prose, "each replay needs a review stop"


def test_skill_scrutinizes_non_code_content_and_constants() -> None:
    """The mandatory review names its categories and hands over to the gate."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)

    assert "## Scrutinize non-code content and constants" in prose
    section = skill.partition("## Scrutinize non-code content and constants")[2]
    section = section.partition("\n## ")[0]
    section_prose = _prose(section)
    for category in (
        "Markdown",
        "lock files",
        "comments and docstrings",
        "file-level text outside any entity",
        "version pins",
        "regular expressions",
        "enum values",
    ):
        assert category in section_prose, f"the review must name {category!r}"
    # The commands themselves are executed in tests/test_weave_scrutiny_commands.py.
    assert "full commit gate" in section_prose, (
        "the review must hand over to the full gate rather than replace it"
    )
    assert "review the staged index, not `HEAD`" in section_prose, (
        "a pre-commit merge review must inspect the staged result"
    )


def test_skill_declares_andon_triggers() -> None:
    """Known evidence failures stop branch advancement before repair guessing."""
    _, skill = _skill_frontmatter()

    assert "## Andon triggers" in _prose(skill), (
        "the workflow must name stop-the-line events"
    )
    for trigger in (
        "target-only path differs",
        "unexplained deletion",
        "new duplication",
        "versions disagree unexpectedly",
        "recovery evidence omits staged, unstaged, or intended untracked work",
        "selects Weave unexpectedly",
        "outside the managed defaults",
        "refused category",
    ):
        assert trigger in skill, f"the andon list must include {trigger!r}"
    assert "not an instruction to guess a repair" in _prose(skill), (
        "an andon event must preserve evidence before remediation"
    )
    assert "expected at the opt-in baseline" not in _prose(skill), (
        "managed enrolment makes selection of the default extensions expected, "
        "so the andon trigger must fire only for unexpected selection"
    )


def test_skill_requires_complete_recovery_evidence_before_destructive_git() -> None:
    """Recovery coverage includes untracked files and neutralizes display diffs."""
    _, skill = _skill_frontmatter()

    assert "staged, unstaged, and intended untracked files" in _prose(skill), (
        "destructive Git operations must account for every local-state class"
    )
    assert "--no-ext-diff --no-textconv --binary" in _prose(skill), (
        "native recovery diffs must bypass display and text-conversion drivers"
    )
    assert "patch that applies successfully does not prove" in _prose(skill), (
        "applicability must not be confused with recovery completeness"
    )


def test_skill_keeps_operation_specific_global_fallbacks() -> None:
    """Each interrupted Git operation is aborted before its retry."""
    _, skill = _skill_frontmatter()

    driver_override = (
        "-c merge.weave.driver='git merge-file --zdiff3 "
        "--marker-size=%L %A %O %B' \\\n"
        "    -c merge.weave.recursive=text"
    )
    required_commands = (
        "git rebase --abort",
        "git -c merge.conflictStyle=zdiff3 \\\n"
        f"    {driver_override} \\\n"
        "    rebase --no-reschedule-failed-exec --no-update-refs \\\n"
        '    --exec "$REPLAY_STEP" --onto "$TARGET" "$BRANCH_BASE"',
        "git merge --abort",
        f"git {driver_override} \\\n    merge <same-original-arguments>",
        "git cherry-pick --abort",
        f"git {driver_override} \\\n    cherry-pick <same-original-arguments>",
    )
    for command in required_commands:
        assert command in skill, (
            f"the fallback must document `{command}` so each operation uses "
            "the driver override for the whole retry"
        )
    assert "git -c core.attributesFile=/dev/null rebase origin/main" not in _prose(
        skill
    ), (
        "the retry must resolve the recorded target, not re-read a remote ref "
        "that may have moved since the candidate identities were recorded"
    )
    assert "check-attr merge -- path" in _prose(skill), (
        "the pre-rebase check remains as diagnosis, not as the safeguard"
    )
    assert "an original\n# --onto boundary carries over" in skill, (
        "an --onto replay must keep its recorded boundary and its per-commit guard"
    )
    assert (
        "Carry an original `--exec` guard forward unchanged; for replayed commits "
        "that are not trusted to execute as the local user, run the retry, guard "
        "included, in an isolated checkout" in _prose(skill)
    ), "a retry must keep the guard and apply the same trust condition"
    assert "rebase retry keeps its gate and review step" in skill, (
        "a plain-rebase retry must not drop the per-replay gate and review stop"
    )
    assert "every continuation starts a new merge" in _prose(skill), (
        "each --continue and authorized --skip must repeat the override"
    )
    assert "`git cherry-pick --continue`" in _prose(skill), (
        "a cherry-pick sequence resumes without the override unless it is repeated"
    )
    assert "`Cannot merge binary files`" in _prose(skill), (
        "the override must state that git merge-file rejects NUL-containing input"
    )
    assert "looks for NUL only in the first 8,000 bytes" in _prose(skill), (
        "the binary check must be limited to the window Git actually scans"
    )


def test_skill_pins_merge_default_in_the_ambient_rebase_example() -> None:
    """Disabling the user attributes file must not reopen the fallback."""
    _, skill = _skill_frontmatter()

    assert (
        "git config --get-regexp '^merge\\.text\\.'   # must print nothing and "
        "exit 1\n"
        "git -c core.attributesFile=/dev/null \\\n"
        "    -c merge.default=text \\\n"
        "    -c merge.conflictStyle=zdiff3 \\\n"
        "    rebase --no-reschedule-failed-exec --no-update-refs \\\n"
        '    --exec "$REPLAY_STEP" --onto "$TARGET" "$BRANCH_BASE"'
    ) in skill, (
        "an ambient-rule rebase must pin `merge.default` as well as disable the "
        "user attributes file, and must resolve the recorded target"
    )
    assert "custom drivers before its built-ins" in _prose(skill), (
        "the narrower route must say why `merge.default=text` can run a "
        "host-defined `text` driver"
    )
    assert "a `merge.text.name` on its own aborts the operation" in _prose(skill), (
        "the narrower route must distinguish a name-only section from an absent "
        "one"
    )
    assert "does not disable the system attributes file" in _prose(skill), (
        "`core.attributesFile=/dev/null` leaves the system attributes file active"
    )
    assert "`GIT_ATTR_NOSYSTEM=1`" in _prose(skill), (
        "the narrower route must name the switch that also drops system rules"
    )
    assert "closes the other route to Weave" in _prose(skill), (
        "the example must explain why the fallback is pinned to the text driver"
    )
    assert "reports the working tree's attributes at the moment it runs" in _prose(
        skill
    ), "the check must be limited to attributes the replay can already see"
    assert "use the driver override for any replay that can add such a rule" in (
        _prose(skill)
    ), "a rule arriving mid-replay must switch to the driver override"
    assert "This prefix belongs on every command of the operation" in _prose(skill), (
        "the narrower prefix must not be presented as a one-off opening command"
    )
    assert "on each `git rebase --continue` and any authorized `git rebase --skip`" in (
        _prose(skill)
    ), "the narrower prefix must be repeated on continuation and on an authorized skip"


def test_skill_recovers_a_completed_operation_by_resetting_the_candidate() -> None:
    """A clean driver exit leaves nothing to abort, so recovery must reset."""
    _, skill = _skill_frontmatter()

    assert 'git reset --hard "$OLD_HEAD"' in skill, (
        "an operation the driver's clean exit allowed to complete must be "
        "recovered by restoring the recorded candidate"
    )
    assert "state those abort commands need is gone and they fail" in _prose(skill), (
        "the workflow must say why `--abort` cannot recover a completed "
        "operation, not merely offer an alternative"
    )
    assert "Only after recovery evidence is verified" in _prose(skill), (
        "the destructive reset must be ordered after recovery evidence, "
        "because it discards staged, unstaged, and untracked work"
    )


def test_skill_distinguishes_attribute_sources_and_bypass_scopes() -> None:
    """The scope matrix preserves the distinct Git attribute levers."""
    _, skill = _skill_frontmatter()

    assert "reports only effective attribute values" in _prose(skill), (
        "the workflow must warn that check-attr hides the attribute source"
    )
    assert "`git config --path --get core.attributesFile`" in _prose(skill), (
        "the workflow must show how to locate the global attributes file"
    )
    assert "prints nothing and exits non-zero when the setting is absent" in _prose(
        skill
    ), "an unset core.attributesFile must not read as an absent global rule"
    assert "| Global | Configured global attributes file" in _prose(skill), (
        "the scope matrix must cover the global attributes file"
    )
    assert (
        "With `GIT_ATTR_NOSYSTEM=1` set when the system file had to be excluded"
        in _prose(skill)
    ), "the global row's verification must exclude the system file it relies on"
    assert "| Tracked | Repository `.gitattributes`" in _prose(skill), (
        "the scope matrix must cover tracked repository attributes"
    )
    assert "| Clone-local | The clone's `info/attributes`" in _prose(skill), (
        "the scope matrix must cover clone-local attributes"
    )
    assert "path/to/file.py !merge" in _prose(skill), (
        "the workflow must show the per-path merge-driver opt-out"
    )
    assert "restore it only after the operation completes" in skill, (
        "the clone-local bypass must not be reverted mid-operation"
    )
    assert "git rev-parse --git-path info/attributes" in _prose(skill), (
        "a linked worktree has a `.git` file, so the attributes path must be "
        "resolved through Git rather than assumed under `.git/info`"
    )
    assert (
        "Inspect the clone's `info/attributes`, resolved with "
        "`git rev-parse --git-path info/attributes`" in _prose(skill)
    ), "the diagnosis step itself must resolve the clone-local attributes path"
    assert "shared by every worktree of the clone" in _prose(skill), (
        "the clone-local file is not scoped to one worktree"
    )
    assert "`/dev/null` alone cannot override those rules" in _prose(skill), (
        "the workflow must state the limits of the global-file override"
    )
    assert "`*.rs !merge` in `.git/info/attributes`" in _prose(skill), (
        "the persistent clone-local opt-out must be documented"
    )
    assert "`*.rs merge=text` in `.gitattributes`" in _prose(skill), (
        "the persistent shared opt-out must be documented"
    )
    assert "a bare `merge` attribute (`*.rs merge`)" in _prose(skill), (
        "the built-in text merge needs a form that a custom `text` driver "
        "cannot redirect"
    )
    assert "`git config --get-regexp '^merge\\.text\\.'` prints nothing" in _prose(
        skill
    ), "`merge=text` must be qualified by the absence of a custom text driver"
    assert "`merge: set`" in _prose(skill), (
        "the check must distinguish a set attribute from a driver name"
    )
    assert (
        "Repository attributes take precedence over the managed user-wide block"
        in _prose(skill)
    ), "the precedence that makes a repository opt-out effective must be stated"
    assert (
        "These persistent forms differ from the command-scoped bypasses"
        in _prose(skill)
    ), "persistent opt-outs must be distinguished from transient overrides"
    assert "Git then consults `merge.default`" in _prose(skill), (
        "an unspecified `merge` attribute must be shown to fall back to "
        "`merge.default`, which can still select Weave"
    )
    assert "is unaffected by `merge.default`" in _prose(skill), (
        "`merge=text` must be presented as the explicit text-driver opt-out"
    )
    assert "git config --get merge.default" in _prose(skill), (
        "recovery must check the fallback driver before treating `unspecified` "
        "as a bypass"
    )
    assert "a closer `.gitattributes` rule" in _prose(skill), (
        "the tracked opt-out must acknowledge higher-precedence attribute sources"
    )
    assert "verify the change with" in _prose(skill), (
        "an attribute opt-out must be verified with `check-attr` after the change"
    )


def test_rebase_skill_routes_garbled_results_to_weave_recovery() -> None:
    """The general rebase workflow points failures to the detailed fallback."""
    rebase_skill = _read(REBASE_SKILL_PATH)

    assert "# Rebase the current branch" in _prose(rebase_skill), (
        "the rebase skill must keep its level-1 title"
    )
    assert (
        "[weave-git-merge recovery and built-in-merge fallback]"
        "(../weave-git-merge/SKILL.md#recover-safely)"
    ) in rebase_skill, "the rebase skill must link to the Weave recovery section"
    assert "before continuing the rebase" in _prose(rebase_skill), (
        "recovery must happen before the rebase is allowed to continue"
    )


def test_rebase_skill_keeps_patch_recovery_clear_of_external_diff_drivers() -> None:
    """Patch-based recovery names the flag that restores a usable diff."""
    rebase_skill = _read(REBASE_SKILL_PATH)

    assert "git diff --no-ext-diff" in _prose(rebase_skill), (
        "patch generation must suppress an external diff driver"
    )
    assert "`diff.external` or `GIT_EXTERNAL_DIFF`" in _prose(rebase_skill), (
        "the guidance must name both ways an external diff driver is configured"
    )
    assert "error: No valid patches in input" in _prose(rebase_skill), (
        "the symptom must be searchable from the error git apply prints"
    )
    assert "Confirm a saved patch starts with `diff --git`" in _prose(rebase_skill), (
        "the reader must be told how to check a patch before applying it"
    )
    assert "prefer `git stash show -p` when the work to recover is a stash" in (
        _prose(rebase_skill)
    ), "stash recovery must point at the command that is already safe"


def test_behaviour_reference_records_known_clean_exit_corruptions() -> None:
    """The reference keeps all observed corruption classes searchable."""
    behaviour = _read(BEHAVIOUR_PATH)

    assert "conflict-free replicated data type (CRDT)" in _prose(behaviour), (
        "the reference must expand CRDT on first use"
    )
    assert (
        "Do not generalize the import-addition case to import relocation" in behaviour
    ), "the reference must scope the safe import case narrowly"
    assert "non-parsing Python despite a clean exit" in _prose(behaviour), (
        "the reference must record the observed Python silent corruption"
    )
    assert "belongs on the line-level-fallback path" in _prose(behaviour), (
        "the reference must state where import relocation should be handled"
    )
    for heading in (
        "### Rust cfg-gated sibling replacement",
        "### Rust re-export duplication",
        "### Markdown doubled blank lines",
    ):
        assert heading in behaviour, f"the reference must retain {heading!r}"
    assert "parsed, compiled, and passed the test suite" in _prose(behaviour), (
        "the Rust semantic corruption must explicitly defeat structural gates"
    )


def test_behaviour_reference_documents_observability_and_weave_check() -> None:
    """The reference names both driver evidence channels and the checker."""
    behaviour = _read(BEHAVIOUR_PATH)

    assert "weave: 5 entities auto-resolved (conflict confidence)" in _prose(
        behaviour
    ), "the known stderr signal must remain searchable"
    assert "WEAVE_EVENT=1" in _prose(behaviour) and "weave-event:" in behaviour, (
        "structured per-merge events must be documented"
    )
    assert (
        "weave --version" in _prose(behaviour) and "weave-driver --version" in behaviour
    ), "CLI and driver provenance must both be recorded"
    assert "Weave 0.5.1 and later provide `weave check`" in _prose(behaviour), (
        "the expected estate baseline must expose the post-merge checker"
    )
    assert "`weave_check` tool" in _prose(behaviour), (
        "the MCP equivalent must be discoverable by agents"
    )
    assert "`weave-warning:` carries one JSON line per semantic warning" in _prose(
        behaviour
    ), "the warning channel must be documented beside the event channel"
    assert "NOTHING WAS CHECKED" in _prose(behaviour), (
        "the no-scope sentence must be searchable from the reference"
    )


def test_behaviour_reference_records_the_estate_baseline_and_version_drift() -> None:
    """The reference separates 0.3.6 facts from 0.5.x facts and the deployment."""
    behaviour = _read(BEHAVIOUR_PATH)

    assert "## Estate baseline" in _prose(behaviour), (
        "the reference must record the deployment the skill assumes"
    )
    assert "Pin Weave to v0.5.1 and make merge-driver activation opt-in" in _prose(
        behaviour
    ), "the deployment change must be named so its source can be found"
    assert "ANSIBLE MANAGED BLOCK - weave merge driver" in _prose(behaviour), (
        "the removed legacy block must be identifiable by its marker"
    )
    assert "That removal was a one-time migration" in _prose(behaviour), (
        "the legacy block removal must read as migration, not current policy"
    )
    assert (
        "a default-path file Git no longer read was inert and left alone"
        in _prose(behaviour)
    ), "the migration must record the inactive default path was left alone"
    assert (
        "a default-path file Git no longer reads is inert and left alone"
        in _prose(behaviour)
    ), "managed enrolment must not imply an inactive default path is written"
    assert "Registration does not activate the driver" in _prose(behaviour), (
        "registration and activation must be stated as separate"
    )
    assert (
        "repository-level-only activation clause is superseded" in _prose(behaviour)
    ), "the legacy opt-in activation policy must be marked superseded"
    assert "dev-env-rocky ADR 011 and PR #231" in _prose(behaviour), (
        "the managed enrolment decision must cite its upstream record"
    )
    assert "Managed user-wide enrolment writes a marker-delimited block" in _prose(
        behaviour
    ), "the managed block must be recorded in the baseline"
    assert "selects `merge=weave` for `rs`, `py`, `ts`, and `tsx` by default" in (
        _prose(behaviour)
    ), "the default enrolled extensions must be recorded"
    assert "refuses data, Markdown, and lock-file extensions user-wide" in _prose(
        behaviour
    ), "the refused categories must be recorded"
    assert "`*.rs !merge` in the clone's `info/attributes`" in _prose(behaviour), (
        "the clone-local persistent opt-out must be recorded"
    )
    assert "An unattended long rebase that did not request dogfooding applies" in (
        _prose(behaviour)
    ), "a tracked opt-in must not survive an unrequested unattended rebase"
    assert "`*.rs merge` rule selects Git's built-in text merge directly" in _prose(
        behaviour
    ), "the reference must offer a form a custom `text` driver cannot redirect"
    assert "the form is safe only when that section is absent" in _prose(behaviour), (
        "`merge=text` must be qualified by the absence of `merge.text.*`"
    )
    assert "custom merge driver text lacks command line" in _prose(behaviour), (
        "the reference must record the name-only abort"
    )
    assert "searches only the first 8,000 bytes" in _prose(behaviour), (
        "the NUL check must be limited to the window Git actually scans"
    )
    assert "not `.lock`" in _prose(behaviour), (
        "setup does not claim `.lock`, so the prohibition must not say it does"
    )
    assert "the registry minus the extensions it declines at the source" in _prose(
        behaviour
    ), "the prohibition must subtract the declined extensions from its claim"
    assert "`*.rs merge=text` rule in `.gitattributes`" in _prose(behaviour), (
        "the tracked persistent opt-out must be recorded"
    )
    assert "because Git then consults `merge.default`" in _prose(behaviour), (
        "the reference must state the merge.default fallback for `!merge`"
    )
    assert (
        "unless a higher-precedence attribute source still selects Weave"
        in _prose(behaviour)
    ), "the reference must qualify the tracked opt-out by attribute precedence"
    assert "removed the watchdog thread and the `WEAVE_TIMEOUT` variable" in _prose(
        behaviour
    ), "the timeout must be recorded as a 0.3.x-only behaviour"
    assert "records them only when `WEAVE_STATS=1` is set" in _prose(behaviour), (
        "lifetime statistics must be recorded as opt-in on 0.5.x"
    )
    assert "38 languages and formats" in _prose(behaviour), (
        "the 0.4.0+ registry-derived setup list must replace the hand list"
    )
    assert "`.hs`, `.vue`, `.svelte`, and `.erb`, are declined" in _prose(behaviour), (
        "the declined extensions must be named"
    )
    assert "they have not been replayed against 0.7.1" in _prose(behaviour), (
        "the pin must not be presented as a fix for the recorded corruptions"
    )


def test_skill_states_the_stage_trust_and_replay_transition_rules() -> None:
    """The invariants the behavioural model encodes are stated in the skill."""
    _, skill = _skill_frontmatter()

    assert "A stage must both exist and parse before it is trusted" in _prose(skill), (
        "stage validity must require existence and a passing parse together"
    )
    assert (
        "never accept a structurally invalid result as a safe stage 2 for the "
        "next replay"
    ) in _prose(skill), (
        "the replay transition rule must forbid laundering a corrupt result"
    )
    assert "outranks every attribute source for that path" in _prose(skill), (
        "the path-specific `!merge` bypass must be explained by attribute precedence"
    )


def test_behaviour_reference_states_propagation_and_global_default_path() -> None:
    """The reference makes replay propagation and the global default explicit."""
    behaviour = _read(BEHAVIOUR_PATH)

    assert "hands it to the next replay as its current side" in _prose(behaviour), (
        "the reference must say how an unguarded corrupt replay propagates"
    )
    assert "an absent setting is not an absent rule" in _prose(behaviour), (
        "an unset core.attributesFile must not be read as no global rule"
    )


REBASE_EXAMPLE_SOURCES = (
    REPO_ROOT / "skills" / "weave-git-merge" / "SKILL.md",
    *sorted((REPO_ROOT / "skills" / "weave-git-merge" / "references").glob("*.md")),
    REPO_ROOT / "docs" / "developers-guide.md",
)
REPLAY_BOUNDARY_EXCEPTION = "# replay-boundary exception:"


def _rebase_invocations(text: str) -> list[tuple[str, str]]:
    """Return each starting `git rebase` command in bash blocks, with its comment."""
    found = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        comment = ""
        for line in block.replace("\\\n", " ").splitlines():
            if line.lstrip().startswith("#"):
                comment += line
                continue
            starts_replay = re.search(r"\bgit\b.*\srebase(\s|$)", line) and not (
                re.search(r"\srebase --(continue|abort|skip|quit|edit-todo)\b", line)
            )
            if starts_replay:
                found.append((line, comment))
            comment = ""
    return found


def test_every_rebase_example_runs_the_gated_procedure() -> None:
    """No documented rebase can move a branch early or widen the replay range."""
    invocations = [
        (path.name, line, comment)
        for path in REBASE_EXAMPLE_SOURCES
        for line, comment in _rebase_invocations(path.read_text(encoding="utf-8"))
    ]
    assert invocations, "the scan must find the documented rebase examples"
    for name, line, comment in invocations:
        if REPLAY_BOUNDARY_EXCEPTION in comment:
            continue
        assert "--no-update-refs" in line, f"{name}: {line.strip()}"
        assert '--onto "$TARGET" "$BRANCH_BASE"' in line, f"{name}: {line.strip()}"
        assert '--exec "$REPLAY_STEP"' in line, f"{name}: {line.strip()}"


def test_skill_handles_pre_060_hint_residue() -> None:
    """The trailing hint of older drivers is removed, and old residue kept apart."""
    _, skill = _skill_frontmatter()
    prose = _prose(skill)
    behaviour = _prose(
        (REPO_ROOT / "skills/weave-git-merge/references/behaviour.md").read_text(
            encoding="utf-8"
        )
    )

    assert "Before 0.6.0 the driver appends the hint as a separate trailing" in prose
    assert "delete it before `git add`" in prose
    assert "weave's teach line is still in the file" in prose, (
        "the skill must name the `weave check` finding for a leftover hint"
    )
    assert "`weave-driver --version`" in prose
    assert "separate mechanical commit" in prose, (
        "committed residue must not be folded into a resolution diff"
    )
    assert "git grep -n \"weave: run 'weave explain\"" in skill
    assert "151e644" in behaviour, "the version history must cite the upstream fix"
