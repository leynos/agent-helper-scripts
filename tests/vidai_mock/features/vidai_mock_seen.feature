Feature: --seen records what the mock received, as the vidai-mock skill documents
  With `--seen` the server keeps every request except its own housekeeping
  paths and lists them oldest first at `GET /seen`. Credential headers are
  stored as `[redacted]`, and `?clear=1` returns the list and then empties it.

  Background:
    Given the seen list is empty

  Scenario: A recorded request has the documented entry shape
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "gpt-seen", "messages": [{"role": "user", "content": "Hi"}]}
      """
    And I read the seen list
    Then the seen list has 1 entry
    And the entry has the keys "seq, kind, socket, method, path, query, headers, message, truncated"
    And the entry's "method" is "POST"
    And the entry's "path" is "/v1/chat/completions"
    And the entry's "kind" is "http"
    And the entry's parsed message has the model "gpt-seen"

  Scenario: A credential header is stored as redacted
    Given the request header "Authorization" is "Bearer sk-secret-value"
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "gpt-seen", "messages": [{"role": "user", "content": "Hi"}]}
      """
    And I read the seen list
    Then the entry's header "authorization" is "[redacted]"
    And the seen list never contains "sk-secret-value"

  Scenario: The health probe is not recorded
    When I GET "/health"
    And I read the seen list
    Then the seen list has 0 entries

  Scenario: Requests are listed oldest first
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "first", "messages": [{"role": "user", "content": "Hi"}]}
      """
    And I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "second", "messages": [{"role": "user", "content": "Hi"}]}
      """
    And I read the seen list
    Then the seen list has 2 entries
    And the models seen, in order, are "first, second"

  Scenario: clear=1 returns the list and then empties it
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "gpt-seen", "messages": [{"role": "user", "content": "Hi"}]}
      """
    And I read the seen list with clear=1
    Then the seen list has 1 entry
    When I read the seen list
    Then the seen list has 0 entries
