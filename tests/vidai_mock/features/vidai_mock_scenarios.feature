Feature: Scripted scenario playback behaves as the vidai-mock skill documents
  A provider that opts in with `scenarios` replays files from
  `<config-dir>/scenarios/<dir>/` event by event. The fixture provider under
  `tests/fixtures/vidai_mock/config` matches `^/demo/v1/messages$` at priority
  100, derives the scenario id from the `x-test-case` request header, falls
  back to its own reply for unknown ids, and streams with `frame_format: raw`.
  Streamed replies are read from the raw chunked framing, so each HTTP chunk,
  its arrival time and the presence of the terminating chunk are all visible.

  Scenario: A vidai-delay directive spaces the events it precedes
    Given the request header "x-test-case" is "delay"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the status is 200
    And the stream ended with its terminating chunk
    And the stream delivered 2 events
    And the second event arrived between 0.3 and 10 seconds after request start

  Scenario: A vidai-split between event and data lines arrives as separate HTTP chunks
    Given the request header "x-test-case" is "split"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the stream ended with its terminating chunk
    And the event line and the data line of the content_block_delta event are separate HTTP chunks

  Scenario: A split never falls inside a line
    Given the request header "x-test-case" is "split"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then every HTTP chunk ends at a line boundary
    And the body is exactly the scenario file with its directives removed

  Scenario: A plain comment line is delivered
    Given the request header "x-test-case" is "heartbeat"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the stream ended with its terminating chunk
    And the body contains the line ": heartbeat"

  Scenario Outline: Directive lines never appear on the wire
    Given the request header "x-test-case" is "<case>"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the body contains no vidai directive

    Examples:
      | case      |
      | delay     |
      | split     |
      | cut       |

  Scenario: A cut after a short delay delivers every prior event and then drops the connection
    Given the request header "x-test-case" is "cut"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the status is 200
    And the stream delivered 2 events
    And the stream ended without its terminating chunk

  Scenario: A cut with no delay can lose the event before it
    Given the request header "X-Vidai-Scenario" is "cut-without-delay"
    When I stream a POST to "/demo/v1/messages" with the JSON body 20 times
      """
      {"model": "demo-model", "stream": true}
      """
    Then the server recorded every explicit no-delay cut request
    And at least one attempt lost the event before the cut

  Scenario: A scripted 404 answers even a streaming request with the body file
    Given the request header "x-test-case" is "missing"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the status is 404
    And the stream header "content-type" is "application/json"
    And the stream body is JSON
      """
      {"error": {"type": "not_found_error", "message": "scripted 404"}}
      """

  Scenario: Without a body file the sse file is the failing reply
    Given the request header "x-test-case" is "refused"
    When I stream a POST to "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model", "stream": true}
      """
    Then the status is 503
    And the stream header "content-type" is "application/json"
    And the stream body is JSON
      """
      {"error": "upstream down"}
      """

  Scenario: An unknown id from X-Vidai-Scenario fails loudly
    Given the request header "X-Vidai-Scenario" is "no-such-scenario"
    When I POST "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model"}
      """
    Then the status is 500
    And the JSON field "error.type" is "vidaimock_scenario_not_found"
    And the JSON field "error.message" starts with "Unknown scenario 'no-such-scenario'"

  Scenario: An unknown key-derived id falls back to the normal provider reply
    Given the request header "x-test-case" is "no-such-scenario"
    When I POST "/demo/v1/messages" with the JSON body
      """
      {"model": "demo-model"}
      """
    Then the status is 200
    And the JSON body is exactly
      """
      {"type": "message", "model": "demo-model"}
      """
