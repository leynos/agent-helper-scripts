# ADR 0012 — `vk reply` posts replies; the helper posts new comments

**Status:** Accepted: the `pr-babysitting` skill replies to existing comments
with `vk reply` and keeps `post-manual-comment.sh` for what vk cannot do.
**Date:** 2027-01-02

## Context and problem statement

The skill posted every manual comment and inline reply with its own shell
helper, through a pool of comment accounts. The helper cannot tell whether an
interrupted write landed, and it does not read the stored comment back.
`vk reply` does both. It cannot open a new top-level comment, which
[leynos/vk#583](https://github.com/leynos/vk/issues/583) tracks, and it is not
present or configured on every host.

## Decision

Reply to an existing conversation comment or review thread with `vk reply`.
Post new top-level comments with the helper. Use the helper for a reply only
where the host cannot use `vk reply`: the command is missing, or it exits 2 with
`invalid_configuration` and nothing posted. Every other failure stops the post.

## Consequences

- There are two credential sources. vk reads the accounts named by the host's
  `[reply]` table, and the helper reads the token pool. Each is provisioned
  separately, and each refuses the lifecycle account.
- A refusal, a rate limit or an unverified write never moves a reply to the
  other route, so the fallback cannot be used to try another account.
- A malformed `[reply]` table shares `invalid_configuration` with an absent one.
  The skill uses the helper and reports the broken configuration.
- The skill depends on the exit codes and `write_state` of `vk reply`, which
  belong to vk.
- When vk can open a comment, the helper's remaining uses can be reconsidered.
