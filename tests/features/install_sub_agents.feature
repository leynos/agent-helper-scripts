Feature: Install agents on a host that Ansible does not manage

  Background:
    Given a clean home directory
    And a manifest declaring one subagent and one script

  Scenario: One command installs everything
    When install-sub-agents runs
    Then all four CLIs have the subagent
    And the script is installed as an executable
    And context_pack is installed

  Scenario: A second run changes nothing
    Given install-sub-agents has run
    When install-sub-agents runs
    Then no file changed in content or modification time

  Scenario: Files the installer does not manage are left alone
    Given a subagent file of the user's own for each CLI
    When install-sub-agents runs
    Then the user's files are unchanged

  Scenario: The user's own Codex settings win
    Given Codex settings the user has chosen
    When install-sub-agents runs
    And install-sub-agents runs
    Then the chosen settings are unchanged
    And the missing settings are filled in

  Scenario: A missing script source stops the run before anything is written
    Given the script source is missing from the checkout
    When install-sub-agents runs
    Then it fails naming the script
    And the home directory is still empty
