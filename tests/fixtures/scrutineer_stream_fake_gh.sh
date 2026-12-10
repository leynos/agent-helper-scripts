#!/usr/bin/env bash
set -u
printf '%s\n' "$*" >> "$FAKE_DIR/invocations.log"
case "$1 $2" in
  "pr view")
    if printf '%s\n' "$*" | grep -q -- '--jq .url'; then
      : > "$FAKE_DIR/url-called"
      if [ "${FAKE_URL_RATE_LIMIT:-0}" = 1 ]; then
        printf 'HTTP 403: API rate limit exceeded.\nRetry-After: 600\n' >&2
        exit 1
      fi
      if [ "${FAKE_URL_FAIL:-0}" = 1 ]; then
        printf 'url resolution failed\n' >&2
        exit 1
      fi
      if [ "${FAKE_URL_STALL:-0}" = 1 ]; then
        sleep 30 &
        sleeper=$!
        trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
        wait "$sleeper"
      fi
      printf '%s\n' 'https://github.com/octo/example/pull/124'
      exit 0
    fi
    if [ "${FAKE_LIVE_HEAD_CHANGE:-0}" = 1 ] \
      && printf '%s\n' "$*" | grep -qE -- '--json headRefOid,baseRefOid( |$)'; then
      printf '{"headRefOid":"head2","baseRefOid":"base1"}\n'
      exit 0
    fi
    if [ "${FAKE_LIVE_READ_FAIL:-0}" = 1 ] \
      && printf '%s\n' "$*" | grep -qE -- '--json headRefOid,baseRefOid( |$)'; then
      printf 'live read failed\n' >&2
      exit 1
    fi
    if [ "${FAKE_VIEW_FAIL:-0}" = 1 ]; then
      printf 'pr view failed\n' >&2
      exit 1
    fi
    if [ "${FAKE_VIEW_RATE_LIMIT:-0}" = 1 ]; then
      printf 'HTTP 403: API rate limit exceeded.\n' >&2
      exit 1
    fi
    if [ "${FAKE_VIEW_STALL:-0}" = 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    if [ "${FAKE_VIEW_DELAY:-0}" -gt 0 ]; then
      sleep "$FAKE_VIEW_DELAY"
    fi
    count_file="$FAKE_DIR/view-count"
    count=$(cat "$count_file" 2>/dev/null || echo 0)
    count=$(( count + 1 ))
    printf '%s' "$count" > "$count_file"
    if [ "${FAKE_CONFIRM_RATE_LIMIT:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      printf 'HTTP 429: rate limit exceeded. Retry-After: 600\n' >&2
      exit 1
    fi
    head="head1"
    if [ "${FAKE_HEAD_CHANGE:-0}" = 1 ]; then
      head="head2"
    fi
    base="base1"
    if [ "${FAKE_BASE_CHANGE:-0}" = 1 ]; then
      base="base2"
    fi
    pending=0
    if [ "${FAKE_PENDING_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_ALWAYS_PENDING:-0}" = 1 ]; then
      pending=1
    fi
    if [ "${FAKE_CONFIRM_PENDING_ONCE:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      pending=1
    fi
    if [ "${FAKE_EXTERNAL_PROVIDERS:-0}" = 1 ]; then
      if [ "${FAKE_PROVIDER_NO_TARGET:-0}" = 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"Build","state":"SUCCESS"}]'
      elif [ "${FAKE_PROVIDER_HISTORICAL:-0}" = 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"Build","state":"SUCCESS","targetUrl":"https://status.example/build"}]'
      else
        rollup='[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","workflowName":"","detailsUrl":"https://app.example/build"}]'
      fi
    elif [ "${FAKE_STATUS_CONTEXT_EXPECTED:-0}" = 1 ]; then
      if [ "$count" -eq 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"legacy-status","state":"EXPECTED"}]'
      else
        rollup='[{"__typename":"StatusContext","context":"legacy-status","state":"SUCCESS"}]'
      fi
    elif [ "${FAKE_STATUS_CONTEXT_PENDING:-0}" = 1 ]; then
      if [ "$count" -eq 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"legacy-status","state":"PENDING"}]'
      else
        rollup='[{"__typename":"StatusContext","context":"legacy-status","state":"SUCCESS"}]'
      fi
    elif [ "${FAKE_DUPLICATE_PENDING:-0}" = 1 ]; then
      rollup='[{"__typename":"CheckRun","name":"Makefile gates","status":"COMPLETED","conclusion":"SUCCESS","workflowName":"CI"},{"__typename":"CheckRun","name":"Makefile gates","status":"IN_PROGRESS","conclusion":"","workflowName":"Other"}]'
    elif [ "$pending" -eq 1 ]; then
      rollup='[{"__typename":"CheckRun","name":"Makefile gates","status":"IN_PROGRESS","conclusion":"","workflowName":"CI"}]'
    else
      rollup='[{"__typename":"CheckRun","name":"Makefile gates","status":"COMPLETED","conclusion":"SUCCESS","workflowName":"CI"}]'
    fi
    if [ -n "${FAKE_ROLLUP_FILE:-}" ] && [ -f "$FAKE_ROLLUP_FILE" ]; then
      rollup=$(cat "$FAKE_ROLLUP_FILE")
    fi
    printf '{"state":"OPEN","isDraft":false,"headRefOid":"%s","baseRefOid":"%s","url":"https://github.com/octo/example/pull/124","statusCheckRollup":%s}\n' "$head" "$base" "$rollup"
    ;;
  "pr checks")
    : > "$FAKE_DIR/checks-called"
    if [ "${FAKE_CHECKS_STALL:-0}" = 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    count=$(cat "$FAKE_DIR/view-count" 2>/dev/null || echo 0)
    if [ "${FAKE_CHECKS_STALL_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    if [ "${FAKE_CHECKS_MIXED:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'Makefile gates\tfail\t1s\t\t\nLint\tpending\t0\t\t\n'
      exit 1
    fi
    if [ "${FAKE_CHECKS_EMPTY_FAIL:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'HTTP 500: server error\n' >&2
      exit 1
    fi
    if [ "${FAKE_CHECKS_PARTIAL:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'Makefile gates\tpass\t1s\t\t\n'
      exit 1
    fi
    pending=0
    if [ "${FAKE_PENDING_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_ALWAYS_PENDING:-0}" = 1 ]; then
      pending=1
    fi
    if [ "${FAKE_CONFIRM_PENDING_ONCE:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      pending=1
    fi
    if [ "${FAKE_STATUS_CONTEXT_EXPECTED:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_STATUS_CONTEXT_PENDING:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_DUPLICATE_PENDING:-0}" = 1 ]; then
      printf 'Makefile gates\tpass\t1s\t\t\nMakefile gates\tpending\t0\t\t\n'
      exit 8
    elif [ "$pending" -eq 1 ]; then
      printf 'Makefile gates\tpending\t0\t\t\n'
      exit 8
    else
      printf 'Makefile gates\tpass\t1s\t\t\n'
    fi
    ;;
  "event listen")
    if [ "${FAKE_FAIL:-0}" = 1 ]; then
      printf 'event stream failed\n' >&2
      exit 1
    fi
    if [ "${FAKE_PREVIEW_DENIED:-0}" = 1 ]; then
      printf 'HTTP 403: This feature is not enabled for this account\n' >&2
      exit 1
    fi
    if [ "${FAKE_LISTEN_EXIT:-0}" -ne 0 ]; then
      printf '%s\n' "${FAKE_NOTICE:-}" >&2
      exit "$FAKE_LISTEN_EXIT"
    fi
    sleeper=''
    trap 'kill "${sleeper:-}" 2>/dev/null || true; printf terminated > "$FAKE_DIR/listener-terminated"; exit 143' TERM
    printf '%s\n' "${FAKE_NOTICE:-}" >&2
    if [ "${FAKE_LISTEN_RATE_LIMIT:-0}" = 1 ]; then
      printf 'HTTP 429: API rate limit exceeded. Retry-After: 600\n' >&2
    fi
    sleep 30 &
    sleeper=$!
    wait "$sleeper"
    ;;
  "api graphql")
    graphql_count_file="$FAKE_DIR/graphql-count"
    graphql_count=$(cat "$graphql_count_file" 2>/dev/null || echo 0)
    graphql_count=$(( graphql_count + 1 ))
    printf '%s' "$graphql_count" > "$graphql_count_file"
    if [ "${FAKE_PROVIDER_RATE_LIMIT_FIRST:-0}" = 1 ]; then
      printf 'HTTP 429: API rate limit exceeded. Retry-After: 600\n' >&2
      exit 1
    fi
    if [ "${FAKE_PROVIDER_RATE_LIMIT_CONFIRM:-0}" = 1 ]       && [ "$graphql_count" -ge 2 ]; then
      printf 'HTTP 429: API rate limit exceeded. Retry-After: 600\n' >&2
      exit 1
    fi
    if [ "${FAKE_PROVIDER_EXTRA_PENDING:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}},{"__typename":"CheckRun","name":"Other","status":"IN_PROGRESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_SLOW_THEN_STALL:-0}" = 1 ]; then
      if printf '%s\n' "$*" | grep -q 'after=cursor-1'; then
        sleep 30 &
        sleeper=$!
        trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
        wait "$sleeper"
      fi
      sleep 1
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":true,"endCursor":"cursor-1"},"nodes":[{"__typename":"CheckRun","name":"Lint","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_PAGINATED:-0}" = 1 ]; then
      if printf '%s\n' "$*" | grep -q 'after=cursor-1'; then
        printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
      else
        printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":true,"endCursor":"cursor-1"},"nodes":[{"__typename":"CheckRun","name":"Lint","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
      fi
    elif [ "${FAKE_PROVIDER_MISSING_CURSOR:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":true},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_STUCK_CURSOR:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":true,"endCursor":"cursor-1"},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_HISTORICAL:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"StatusContext","context":"Build","state":"SUCCESS","creator":{"login":"app-b"}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_NO_TARGET:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"StatusContext","context":"Build","state":"SUCCESS","creator":{"login":"app-a"}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_PENDING:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"CheckRun","name":"Build","status":"IN_PROGRESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    elif [ "${FAKE_PROVIDER_PENDING_AND_COMPLETE:-0}" = 1 ]; then
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","checkSuite":{"app":{"slug":"app-a","name":"App A"}}},{"__typename":"CheckRun","name":"Build","status":"IN_PROGRESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    else
      printf '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"pageInfo":{"hasNextPage":false},"nodes":[{"__typename":"CheckRun","name":"Build","status":"COMPLETED","conclusion":"SUCCESS","checkSuite":{"app":{"slug":"app-a","name":"App A"}}}]}}}}}}\n'
    fi
    ;;
  *)
    printf 'unexpected gh invocation: %s\n' "$*" >&2
    exit 2
    ;;
esac
