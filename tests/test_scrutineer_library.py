"""Option parsing and child bookkeeping of ``scrutineer-common``.

Each test sources the library and calls one function: the option parser's two
less travelled paths and the list of tracked children that the exit trap
stops. The rate-limit functions are covered by
``test_scrutineer_rate_limit_properties``.
"""

from __future__ import annotations

import subprocess
import typing as typ

import pytest
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import BASH, _bundle, _environment

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

def _library(
    tmp_path: Path, script: str
) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a shell that has sourced the common library."""
    preamble = (
        f"set -euo pipefail\n. {SCRIPTS_DIR / 'scrutineer-common'}\n"
        f"scrutineer_script=test\nstatus_state_dir={_bundle(tmp_path)}\n"
        f"repo=octo/example\nbundle_dir=$status_state_dir\n"
    )
    return subprocess.run(  # noqa: S603 - fixed test script.
        [BASH, "-c", preamble + script],
        env=_environment(tmp_path),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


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
