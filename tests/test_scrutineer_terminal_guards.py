"""Guards that keep the two wait scripts from reporting a wrong success.

Each test gives ``scrutineer-stream-wait`` or ``scrutineer-status-wait`` a
check set that looks finished while something the verdict depends on cannot be
established: the expected check names, an expected check in the confirming
read, or the provider read. The same fake ``gh`` without the fault ends
``terminal``, which shows that the fault alone holds the wait. Nothing here
reaches GitHub.
"""

from __future__ import annotations

import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import (
    _arguments,
    _bundle,
    _environment,
    _fake_gh,
    _run,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)


def _view(name: str) -> str:
    """Return a ``pr view`` reply whose only check, ``name``, has passed."""
    return (
        '{"headRefOid":"head1","baseRefOid":"base1","statusCheckRollup":'
        f'[{{"__typename":"CheckRun","name":"{name}","status":"COMPLETED",'
        '"conclusion":"SUCCESS"}]}'
    )


_PROVIDER = (
    '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{'
    '"pageInfo":{"hasNextPage":false,"endCursor":null},"nodes":['
    '{"__typename":"CheckRun","name":"CI","status":"COMPLETED",'
    '"conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a",'
    '"name":"App A"}}}]}}}}}}'
)


def _gh(confirm: str = "CI", provider_reads: int = 99) -> str:
    """Return a fake ``gh`` whose checks have all passed.

    ``confirm`` names the check the confirming read reports, and only the
    first ``provider_reads`` provider reads answer.
    """
    return f"""\
case "$*" in
  *"--jq .url"*) echo https://github.com/octo/example/pull/124 ;;
  "event listen"*) echo "Listening for events" >&2; exec sleep 20 ;;
  "pr checks"*) printf 'CI\\tpass\\t1m\\thttps://ci.example/1\\t\\n' ;;
  "api graphql"*)
    echo read >> "$FAKE_DIR/provider.reads"
    if [ "$(wc -l < "$FAKE_DIR/provider.reads")" -gt {provider_reads} ]; then
      echo 'HTTP 502' >&2
      exit 1
    fi
    echo '{_PROVIDER}'
    ;;
  *"--json headRefOid,baseRefOid,statusCheckRollup"*) echo '{_view(confirm)}' ;;
  *) echo '{_view("CI")}' ;;
esac
"""


def _wait(
    tmp_path: Path, name: str, body: str, expected: str, *, readable: bool = True
) -> str:
    """Run one wait script briefly and return why it stopped."""
    bundle = _bundle(tmp_path)
    checks = bundle / "expected-checks.txt"
    checks.write_text(f"{expected}\n", encoding="utf-8")
    if not readable:
        checks.chmod(0)
    _fake_gh(tmp_path / "bin", body)
    completed = _run(
        SCRIPTS_DIR / name,
        [*_arguments(name, bundle), "--allowance", "8", "--checkpoint", "1"],
        _environment(tmp_path),
    )
    assert completed.returncode == 0, outcome(tmp_path, completed)
    key = "stop_reason" if name.endswith("stream-wait") else "status_only_stop"
    fields = dict(
        line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line
    )
    return fields[key]


@pytest.mark.parametrize(
    ("readable", "stop"),
    [(True, "terminal"), (False, "observation-error")],
    ids=("readable", "unreadable"),
)
def test_unreadable_expected_checks_are_not_an_empty_list(
    tmp_path: Path, readable: bool, stop: str
) -> None:
    """A stream wait that cannot read the names cannot say they all passed."""
    observed = _wait(tmp_path, "scrutineer-stream-wait", _gh(), "CI", readable=readable)

    assert observed == stop, outcome(
        observed.tmp_path,
        observed.completed,
        f"unreadable expected checks must not pass: readable={readable!r}, got "
        f"{observed!r}",
    )


@pytest.mark.parametrize(
    ("confirm", "stop"),
    [("CI", "terminal"), ("Other", "bounded-call")],
    ids=("present", "missing"),
)
def test_the_confirming_read_must_hold_every_expected_check(
    tmp_path: Path, confirm: str, stop: str
) -> None:
    """A check that drops out before confirmation holds the status wait."""
    observed = _wait(tmp_path, "scrutineer-status-wait", _gh(confirm), "CI")

    assert observed == stop, outcome(
        observed.tmp_path,
        observed.completed,
        f"the confirming read must hold a missing check: got {observed!r}, want "
        f"{stop!r}",
    )


@pytest.mark.parametrize(
    ("provider_reads", "stop"),
    [(99, "terminal"), (1, "bounded-call")],
    ids=("complete", "confirmation-unread"),
)
def test_an_incomplete_provider_read_holds_the_confirmation(
    tmp_path: Path, provider_reads: int, stop: str
) -> None:
    """A provider entry that cannot be confirmed is not confirmed."""
    body = _gh(provider_reads=provider_reads)

    observed = _wait(tmp_path, "scrutineer-status-wait", body, "app-a::CI")

    assert observed == stop, outcome(
        observed.tmp_path,
        observed.completed,
        f"an incomplete provider read must hold the confirmation: got {observed!r}, "
        f"want {stop!r}",
    )
