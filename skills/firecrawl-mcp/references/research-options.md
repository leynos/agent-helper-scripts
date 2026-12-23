# Research and Developer Index searches

Use the [Research Index](https://docs.firecrawl.dev/features/research) for
published methods and evaluations. Use the
[Developer Index](https://docs.firecrawl.dev/features/developer) for
implementation experience. If a tool is missing, search for and open the
primary material directly. Record gaps in coverage. Keep private details out of
queries.

## Find and verify papers

For a known identifier, start at inspection. Otherwise, try a question about
the desired outcome and another about a competing method. Deduplicate by
identifier. Stop when new searches repeat the evidence or the decision is
settled.

1. Call `firecrawl_research_search_papers` with
   `{"query":"retrieval augmented generation for question answering","k":10}`.
   Narrow with inclusive `from` and `to` dates (`YYYY-MM-DD`). All supplied
   `authors` and `categories` filters must match. A restrictive arXiv category
   can hide relevant work from other sources.
2. Call `firecrawl_research_inspect_paper` with
   `{"paperId":"arxiv:2005.11401"}`. Check authors, date, revision, and
   identifiers before citing. Check publication and peer review separately.
3. Expand a strong seed with `firecrawl_research_related_papers` and
   `{"seed_ids":["arxiv:2005.11401"],"intent":"retrieval evaluation","mode":"citers","k":5}`.
   Use `references` for foundations, `citers` for subsequent evaluations, and
   `similar` for neighbouring methods. One similarity search already explores
   multiple rounds. Supply up to ten seeds and optionally rerank.
4. Ask `firecrawl_research_read_paper` a focused question with
   `{"paperId":"arxiv:2005.11401","question":"Which Wikipedia snapshot was indexed?","k":4}`.
   Check the passage against the method and cite the original paper. Check
   equations and tables in the publication. Missing passages or unavailable
   full text leave the claim unresolved.

These four tools cost zero credits. Each call uses one team request from the
[shared Research Index quota](https://docs.firecrawl.dev/rate-limits#government-and-research-indexes).
Respect `Retry-After` on 429. The daily allowance resets at midnight UTC. A
web search filtered to academic sites has separate pricing.

## Check implementation experience

Use `firecrawl_developer_search` with
`{"query":"incremental builds stale dependency invalidation","k":10}`. Start
with ten matches. Budget two credits per started group of ten results (11
results cost four credits). The supported range for `k` is 1 to 100. The old
`firecrawl_research_search_github` endpoint returns 410 Gone.

Read the original links behind matched passages. Check affected versions, issue
resolution, and whether a proposed change shipped. For an exact symbol or a
known revision, inspect the repository directly. Keep reported user experience
distinct from measured behaviour.
