"""Install the managed subagents and scripts on hosts without Ansible.

``manifest_yaml.py`` reads the manifest and ``manifest.py`` validates it into
the values of ``model.py``; ``providers/`` holds each CLI's rules and file;
``install.py`` plans and applies the changes. ``install-sub-agents`` runs the
package through ``scripts/install_sub_agents_cli.py``. It reproduces what the
playbook's ``df12.agent_configs`` modules write for the same entry, and
``make parity-check`` compares the two at a pinned commit.
"""
