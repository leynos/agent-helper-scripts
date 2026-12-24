"""The shared rate-limit state of ``agents/scripts/scrutineer-common``.

Each test sources the library and calls one function: the recovery read after
a deferred probe, the back-off policy, the bounded quota probe, the clock and
the bookkeeping of tracked children. Every ``gh`` here is a fake.
"""

from __future__ import annotations

import subprocess
import time
import typing as typ

import pytest
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import BASH, _bundle, _calls, _environment, _fake_gh

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

_NOW = 1_000_000


def _library(
    tmp_path: Path, script: str, *, gh: str = "exit 0\n", **extra: str
) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a shell that has sourced the common library."""
    _fake_gh(tmp_path / "bin", gh)
    preamble = (
        f"set -euo pipefail\n. {SCRIPTS_DIR / 'scrutineer-common'}\n"
        f"scrutineer_script=test\nstatus_state_dir={_bundle(tmp_path)}\n"
        f"repo=octo/example\nbundle_dir=$status_state_dir\n"
    )
    return subprocess.run(  # noqa: S603 - fixed test script.
        [BASH, "-c", preamble + script],
        env=_environment(tmp_path) | extra,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


def _state(tmp_path: Path, name: str) -> str:
    """Return one rate-limit state file without its final newline."""
    return (tmp_path / "bundle" / name).read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    ("not_before", "existing", "expected"),
    [(0, 0, 500), (900, 0, 900), (0, 800, 800)],
    ids=("quota-reset", "not-before-is-later", "existing-backoff-is-later"),
)
def test_recovery_backs_off_until_the_latest_bound(
    tmp_path: Path, not_before: int, existing: int, expected: int
) -> None:
    """A due probe records the latest of the three times it knows."""
    bundle = _bundle(tmp_path)
    (bundle / "status-check.recovery-due").write_text(f"graphql\n{not_before}\n")
    if existing:
        (bundle / "status-check.backoff").write_text(f"{existing}\n")

    completed = _library(
        tmp_path, "recover_rate_limit_if_due || echo held\n", gh="echo 500\n"
    )

    assert completed.stdout == "held\n", completed.stderr
    assert _state(tmp_path, "status-check.backoff") == str(expected)
    assert _state(tmp_path, "status-check.deferred") == f"backoff until {expected}"
    assert not (bundle / "status-check.recovery-due").exists()
    assert "resources.graphql.reset" in _calls(tmp_path)[0]


@pytest.mark.parametrize(
    "script",
    [
        'printf "core\\n0\\n" > "$bundle_dir/status-check.recovery-due"\n'
        "recover_rate_limit_if_due || :\n",
        'probe_rate_limit core 0 0\n',
    ],
    ids=("recovery", "probe"),
)
def test_the_quota_is_read_from_the_repository_host(
    tmp_path: Path, script: str
) -> None:
    """A ``HOST/OWNER/REPO`` repository asks its own host."""
    completed = _library(
        tmp_path, "repo=ghe.example/octo/example\n" + script, gh="echo 500\n"
    )

    assert completed.returncode == 0, completed.stderr
    assert "--hostname ghe.example " in _calls(tmp_path)[0]


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"SCRUTINEER_NOW_NS": "1234"}, "1234\n"),
        ({"SCRUTINEER_NOW": "12"}, "12000000000\n"),
    ],
    ids=("nanoseconds", "seconds"),
)
def test_the_clock_can_be_fixed(
    tmp_path: Path, extra: dict[str, str], expected: str
) -> None:
    """A fixed time is reported in nanoseconds."""
    completed = _library(tmp_path, "now_epoch_ns\n", **extra)

    assert completed.stdout == expected, completed.stderr


@pytest.mark.parametrize(
    ("retry", "reset", "api_state", "existing", "expected"),
    [
        ("", "", f"0 {_NOW + 10}", 0, _NOW + 60),
        ("", "", f"0 {_NOW + 600}", 0, _NOW + 600),
        ("5", "", f"0 {_NOW + 10}", 0, _NOW + 60),
        ("5", "", "", _NOW + 900, _NOW + 900),
    ],
    ids=(
        "exhausted-floor",
        "exhausted-reset",
        "exhausted-floor-over-retry-after",
        "existing-backoff-is-later",
    ),
)
def test_the_back_off_never_undercuts_its_floor_or_the_existing_one(
    tmp_path: Path,
    retry: str,
    reset: str,
    api_state: str,
    existing: int,
    expected: int,
) -> None:
    """The policy takes a minute at least and never shortens a back-off."""
    completed = _library(
        tmp_path,
        f'rate_limit_policy {_NOW} "{retry}" "{reset}" "{api_state}" {existing}\n'
        'echo "$policy_backoff"\n',
    )

    assert completed.stdout == f"{expected}\n", completed.stderr


def test_a_probe_past_its_deadline_asks_nothing(tmp_path: Path) -> None:
    """With no time left the probe is left for a new call."""
    completed = _library(
        tmp_path,
        f'probe_rate_limit core {_NOW} {_NOW}\necho "$probe_recovery_due"\n',
    )

    assert completed.stdout == "1\n", completed.stderr
    assert _calls(tmp_path) == []


def test_a_probe_does_not_outlast_its_deadline(tmp_path: Path) -> None:
    """A hung quota read ends when the caller's deadline does."""
    started = time.monotonic()
    completed = _library(
        tmp_path,
        'now=$(date +%s)\nprobe_rate_limit core "$(( now + 1 ))" "$now"\n',
        gh="exec sleep 40\n",
    )

    assert completed.returncode == 0, completed.stderr
    assert time.monotonic() - started < 4


def test_a_limit_with_no_time_to_probe_leaves_recovery_due(
    tmp_path: Path,
) -> None:
    """The resource is kept for the call that can still ask."""
    completed = _library(
        tmp_path,
        'echo "HTTP 429" > "$bundle_dir/err"\n'
        'record_rate_limit "$bundle_dir/err" graphql 1\n',
    )

    assert completed.returncode == 0, completed.stderr
    assert _state(tmp_path, "status-check.recovery-due").startswith("graphql\n")
    assert _state(tmp_path, "status-check.deferred") == "recovery due in a new call"
    assert _calls(tmp_path) == []


def test_forgetting_a_child_keeps_the_others(tmp_path: Path) -> None:
    """The exit trap must still know every child that has not been joined."""
    completed = _library(
        tmp_path,
        "scrutineer_track 11\nscrutineer_track 22\nscrutineer_track 33\n"
        'scrutineer_forget 22\necho "${scrutineer_children[*]}"\n',
    )

    assert completed.stdout == "11 33\n", completed.stderr


def test_an_accepted_option_with_no_meaning_is_refused(tmp_path: Path) -> None:
    """A script cannot accept a name the parser does not set."""
    completed = _library(
        tmp_path, 'scrutineer_parse_options "nonsense" --nonsense 1\n'
    )

    assert completed.returncode == 2, completed.stderr
    assert "unknown option: --nonsense" in completed.stderr


def test_an_option_may_carry_its_value_after_an_equals_sign(
    tmp_path: Path,
) -> None:
    """``--name=value`` sets the same input as ``--name value``."""
    completed = _library(
        tmp_path,
        'scrutineer_parse_options "expected-checks" --expected-checks=a=b\n'
        'echo "$expected_checks_file"\n',
    )

    assert completed.stdout == "a=b\n", completed.stderr
