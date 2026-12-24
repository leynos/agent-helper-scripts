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
import getpass
import json
import os
from pathlib import Path
import shutil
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
    "Check the manifest's subagent scripts",
    "Check the subagent script paths",
    "Check the subagent script sources stay in the checkout",
    "Ensure ~/.local/bin directory exists for helper executables",
    "Install the manifest's subagent scripts",
    "Configure Codex CLI subagents",
    "Configure Claude Code subagents",
    "Configure Factory Droid subagents",
    "Remove retired subagent scripts",
)
_ROLE_ROOT = "ansible/ansible_collections/df12/workstation/roles/agent_tools"
#: The variables of the role that name executables a script may not replace.
_NAME_LISTS = ("agent_tools_helper_executables", "agent_tools_reserved_executables")
_LAUNCHER_PATHS = (
    "agent_tools_codegraph_launcher_path",
    "agent_tools_playwright_wrapper_path",
)
_FIXTURE_SCRIPTS = Path(__file__).with_name("scripts")

Playbook = cabc.Callable[..., subprocess.CompletedProcess[str]]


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
    for task in selected:
        if included := task.get("ansible.builtin.include_tasks"):
            task["ansible.builtin.include_tasks"] = str(root / _ROLE / included)
    return root, selected


@pytest.fixture(scope="session")
def role_names(
    role_tasks: tuple[Path, list[dict[str, object]]],
) -> dict[str, object]:
    """Return the role's own variables that reserve script names.

    Parameters
    ----------
    role_tasks : tuple of (Path, list of dict)
        Checkout root and the role's selected tasks, from the ``role_tasks`` fixture.

    Returns
    -------
    dict[str, object]
        The ``agent_tools_helper_executables`` and ``agent_tools_reserved_executables``
        lists from ``vars/main.yml``, and the ``agent_tools_codegraph_launcher_path``
        and ``agent_tools_playwright_wrapper_path`` values from ``defaults/main.yml``,
        keyed by variable name.
    """
    role = role_tasks[0] / _ROLE_ROOT
    declared = yaml.safe_load((role / "vars/main.yml").read_text(encoding="utf-8"))
    defaults = yaml.safe_load(
        (role / "defaults/main.yml").read_text(encoding="utf-8")
    )
    return {key: declared[key] for key in _NAME_LISTS} | {
        key: defaults[key] for key in _LAUNCHER_PATHS
    }


@pytest.fixture
def playbook(
    tmp_path: Path,
    role_tasks: tuple[Path, list[dict[str, object]]],
    role_names: dict[str, object],
) -> Playbook:
    """Return a function that provisions a manifest into a home directory."""
    root, tasks = role_tasks
    work = tmp_path / "ansible"

    def run(
        manifest: str, home: Path, scripts: Path = _FIXTURE_SCRIPTS
    ) -> subprocess.CompletedProcess[str]:
        """Provision ``manifest`` for the user whose home is ``home``."""
        (work / "helper/agents").mkdir(parents=True, exist_ok=True)
        (work / "helper/agents/subagents.yml").write_text(manifest, encoding="utf-8")
        shutil.rmtree(work / "helper/agents/scripts", ignore_errors=True)
        shutil.copytree(scripts, work / "helper/agents/scripts")
        play = [{"hosts": "localhost", "gather_facts": True, "tasks": tasks}]
        (work / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        variables = {
            "ansible_connection": "local",
            "ansible_python_interpreter": sys.executable,
            "agent_tools_repos": {"agent_helper": str(work / "helper")},
            "agent_tools_run_runtime_config": True,
            "agent_tools_factory_droid_requested": True,
            "agent_tools_configure_factory_droid_runtime": True,
            "agent_tools_local_bin_available": True,
            "agent_tools_subagent_manifest_deferred": False,
            "agent_tools_user": getpass.getuser(),
            **role_names,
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
