Feature: The vidai-mock skill's claims about bundled providers hold on the pinned release
  The skill documents what VidaiMock 0.5.0 does with no configuration at all:
  its liveness path, provider-shaped errors, reported models, deterministic
  usage, request validation, the tool loop and streaming framing. Each
  scenario restates one of those claims and checks it against the real,
  digest-pinned binary, started with `--host 127.0.0.1`, `--seen`,
  `--mode realistic` and `--max-body-mb 1`.

  Scenario: The skill targets the release the suite runs
    Then the skill's target version is the pinned version
    And the pinned binary reports that version

  Scenario: Liveness is a cheap health check
    When I GET "/health"
    Then the status is 200
    And the JSON body is exactly
      """
      {"status": "ok"}
      """

  Scenario: Anthropic messages without max_tokens fail like the real API
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 400
    And the JSON body is exactly
      """
      {"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens: Field required"}}
      """

  Scenario: Supplying max_tokens is what removes the validation error
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "max_tokens": 16, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON field "type" is "message"

  Scenario: An OpenAI chat reply reports the requested model
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "gpt-x-1", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON field "model" is "gpt-x-1"

  Scenario: An Anthropic reply reports the requested model
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude-test-9", "max_tokens": 16, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON field "model" is "claude-test-9"

  Scenario: A forced 429 on OpenAI is a rate_limit_exceeded envelope
    Given the request header "X-Mock-Status" is "429"
    When I POST "/v1/chat/completions" with the JSON body
      """
      {"model": "gpt-4", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 429
    And the JSON field "error.type" is "rate_limit_exceeded"
    And the response header "retry-after" is "2"

  Scenario: A forced 429 on Anthropic is a rate_limit_error envelope with retry-after
    Given the request header "X-Mock-Status" is "429"
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "max_tokens": 16, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 429
    And the JSON field "type" is "error"
    And the JSON field "error.type" is "rate_limit_error"
    And the response header "retry-after" is "2"

  Scenario: A forced 429 on Gemini is RESOURCE_EXHAUSTED
    Given the request header "X-Mock-Status" is "429"
    When I POST "/v1beta/models/g:generateContent" with the JSON body
      """
      {"contents": [{"parts": [{"text": "Hi"}]}]}
      """
    Then the status is 429
    And the JSON field "error.status" is "RESOURCE_EXHAUSTED"
    And the JSON field "error.code" is 429

  Scenario: A successful Anthropic reply carries request-id and rate-limit headers
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "max_tokens": 16, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the response carries a "request-id" header
    And the response carries a "anthropic-ratelimit-requests-limit" header
    And the response has no "retry-after" header

  Scenario: The chaos_status query forces a provider-shaped failure per URL
    When I POST "/v1/chat/completions?chaos_status=503" with the JSON body
      """
      {"model": "gpt-4", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 503
    And the JSON field "error.type" is "server_error"

  Scenario: The error simulator answers with the requested code
    When I POST "/error/418" with the JSON body
      """
      {}
      """
    Then the status is 418

  Scenario: X-Vidai-Usage sets exact Anthropic usage numbers
    Given the request header "X-Vidai-Usage" is "input=120,output=30,cached=100"
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "max_tokens": 64, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON field "usage.input_tokens" is 120
    And the JSON field "usage.output_tokens" is 30
    And the JSON field "usage.cache_read_input_tokens" is 100

  Scenario: X-Vidai-Output-Tokens returns that many words and reports that many tokens
    Given the request header "X-Vidai-Output-Tokens" is "7"
    When I POST "/v1/messages" with the JSON body
      """
      {"model": "claude", "max_tokens": 64, "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON field "usage.output_tokens" is 7
    And the JSON field "content.0.text" has 7 words

  Scenario: An empty request body still reaches the provider
    When I POST "/v1/chat/completions" with an empty body
    Then the status is 200
    And the JSON field "object" is "chat.completion"

  Scenario: A body over --max-body-mb is refused with 413
    When I POST "/v1/chat/completions" with a body of 1100000 bytes
    Then the status is 413

  Scenario: Anthropic token counting answers with input_tokens
    When I POST "/v1/messages/count_tokens" with the JSON body
      """
      {"model": "claude", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 200
    And the JSON body has an integer "input_tokens"

  Scenario: The Gemini models list is served
    When I GET "/v1beta/models"
    Then the status is 200
    And the JSON field "data.0.object" is "model"

  Scenario: Only the Gemini OpenAI embeddings shim exists under /v1beta/openai
    When I POST "/v1beta/openai/embeddings" with the JSON body
      """
      {"model": "text-embedding-004", "input": "Hi"}
      """
    Then the status is 200
    And the JSON field "data.0.object" is "embedding"
    When I POST "/v1beta/openai/chat/completions" with the JSON body
      """
      {"model": "gemini", "messages": [{"role": "user", "content": "Hi"}]}
      """
    Then the status is 404

  Scenario: The Responses WebSocket route refuses a plain GET
    When I GET "/v1/responses"
    Then the status is 405

  Scenario: A tool-declaring chat with no tool result asks for the tool
    When I POST "/v1/chat/completions" with the JSON body
      """
      {
        "model": "gpt-4o",
        "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {}}}],
        "messages": [{"role": "user", "content": "Weather in London?"}]
      }
      """
    Then the status is 200
    And the JSON field "choices.0.finish_reason" is "tool_calls"
    And the JSON field "choices.0.message.tool_calls.0.function.name" is "get_weather"

  Scenario: A tool result in history terminates the loop with plain text
    When I POST "/v1/chat/completions" with the JSON body
      """
      {
        "model": "gpt-4o",
        "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {}}}],
        "messages": [
          {"role": "user", "content": "Weather in London?"},
          {"role": "assistant", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_weather", "arguments": "{}"}}
          ]},
          {"role": "tool", "tool_call_id": "c1", "content": "15C cloudy"}
        ]
      }
      """
    Then the status is 200
    And the JSON field "choices.0.finish_reason" is "stop"
    And the JSON field "choices.0.message.content" starts with "Based on the tool results"

  Scenario: An OpenAI stream ends with a usage chunk and then [DONE]
    When I stream a POST to "/v1/chat/completions" with the JSON body
      """
      {
        "model": "gpt-4",
        "stream": true,
        "stream_options": {"include_usage": true},
        "messages": [{"role": "user", "content": "count to five"}]
      }
      """
    Then the status is 200
    And the stream ended with its terminating chunk
    And the last data line is "data: [DONE]"
    And the data line before it is a usage chunk with empty choices

  Scenario: A Gemini stream ends on a STOP frame
    When I stream a POST to "/v1beta/models/g:streamGenerateContent?alt=sse" with the JSON body
      """
      {"contents": [{"parts": [{"text": "Hi"}]}]}
      """
    Then the status is 200
    And the terminal Gemini frame has finishReason "STOP"

  Scenario: The status endpoint reports the resolved configuration
    When I GET "/status"
    Then the status is 200
    And the JSON body has the keys "seen, max_body_mb"
    And the JSON field "max_body_mb" is 1
    And the JSON field "latency.mode" is "realistic"
