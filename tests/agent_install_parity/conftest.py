"""Run the pinned playbook's subagent tasks against a temporary home.

These fixtures serve ``test_parity.py``. The provisioning tasks are lifted from
the role itself, so the mapping from manifest fields to module parameters is the
playbook's own, not a copy. ``pin.toml`` names the commit, and
``scripts/df12_ansible_checkout.py`` verifies the checkout that
``make df12-ansible`` fetched. A missing input fails the run; nothing here
skips.
"""

from __future__ import annotations

import collections.abc as cabc
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

# E402: the import can only follow the insertion of scripts/ into sys.path.
import df12_ansible_checkout  # noqa: E402

_ROLE = "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks"
_TASKS = (
    "Load agent_tools subagent manifest",
    "Configure Codex CLI subagents",
    "Configure Claude Code subagents",
    "Configure Factory Droid subagents",
)

Playbook = cabc.Callable[[str, Path], subprocess.CompletedProcess[str]]


@pytest.fixture(scope="session")
def role_tasks() -> tuple[Path, list[dict[str, object]]]:
    """Return the pinned checkout and the role tasks under comparison."""
    pin = df12_ansible_checkout.load_pin(Path(__file__).with_name("pin.toml"))
    try:
        root = df12_ansible_checkout.verify(df12_ansible_checkout.default_home(), pin)
    except df12_ansible_checkout.CheckoutError as error:
        pytest.fail(str(error), pytrace=False)
    tasks = yaml.safe_load((root / _ROLE / "main.yml").read_text(encoding="utf-8"))
    by_name = {task.get("name"): task for task in tasks}
    missing = [name for name in _TASKS if name not in by_name]
    assert not missing, f"the pinned role no longer has these tasks: {missing}"
    selected = [by_name[name] for name in _TASKS]
    selected[0]["ansible.builtin.include_tasks"] = str(
        root / _ROLE / "subagent_manifest.yml"
    )
    return root, selected


@pytest.fixture
def playbook(
    tmp_path: Path, role_tasks: tuple[Path, list[dict[str, object]]]
) -> Playbook:
    """Return a function that provisions a manifest into a home directory."""
    root, tasks = role_tasks
    work = tmp_path / "ansible"

    def run(manifest: str, home: Path) -> subprocess.CompletedProcess[str]:
        """Provision ``manifest`` for the user whose home is ``home``."""
        (work / "helper/agents").mkdir(parents=True, exist_ok=True)
        (work / "helper/agents/subagents.yml").write_text(manifest, encoding="utf-8")
        play = [{"hosts": "localhost", "gather_facts": False, "tasks": tasks}]
        (work / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        variables = {
            "ansible_connection": "local",
            "ansible_python_interpreter": sys.executable,
            "agent_tools_repos": {"agent_helper": str(work / "helper")},
            "agent_tools_run_runtime_config": True,
            "agent_tools_factory_droid_requested": True,
            "agent_tools_configure_factory_droid_runtime": True,
        }
        env = {
            **os.environ,
            "HOME": str(home),
            "ANSIBLE_COLLECTIONS_PATH": str(root / "ansible"),
            "ANSIBLE_HOME": str(work / "home"),
            "ANSIBLE_LOCAL_TEMP": str(work / "local"),
            "ANSIBLE_REMOTE_TEMP": str(work / "remote"),
            "LC_ALL": "C.UTF-8",
        }
        env.pop("ANSIBLE_CONFIG", None)
        return subprocess.run(
            [
                str(Path(sys.executable).with_name("ansible-playbook")),
                "--inventory",
                "localhost,",
                "--extra-vars",
                json.dumps(variables),
                str(work / "play.yml"),
            ],
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )

    return run
