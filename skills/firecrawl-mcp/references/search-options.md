# Search Options Reference

Common parameters for `firecrawl_search`.

## Parameters

| Parameter       | Type     | Default           | Description                                                                        |
| --------------- | -------- | ----------------- | ---------------------------------------------------------------------------------- |
| `query`         | string   | *required*        | The search query                                                                   |
| `limit`         | integer  | —                 | Maximum results to return. Applies **per source type** when using multiple sources |
| `location`      | string   | —                 | Geographic location for results (e.g. `"United States"`, `"United Kingdom"`)       |
| `tbs`           | string   | —                 | Time-based filter (see below)                                                      |
| `filter`        | string   | —                 | Additional search filter                                                           |
| `sources`       | array    | Profile-dependent | Source types (see below)                                                           |
| `categories`    | string[] | —                 | Category filters (see below)                                                       |
| `scrapeOptions` | object   | —                 | Options for scraping each result page (see below)                                  |
| `enterprise`    | string[] | —                 | Enterprise options: `"default"`, `"anon"`, `"zdr"`                                 |

Authenticated cloud searches can include Alexandria suggestions even with an
explicit web source. Use `domainTools: false` to disable domain matching. For
discovery alone use `{"sources":["alexandria"],"query":"consumer prices"}`.
Check [the Alexandria budget](alexandria-options.md) before execution. For
papers and developer passages see [index searches](research-options.md).

## Time-based filtering (`tbs`)

| Value   | Meaning    |
| ------- | ---------- |
| `qdr:h` | Past hour  |
| `qdr:d` | Past day   |
| `qdr:w` | Past week  |
| `qdr:m` | Past month |
| `qdr:y` | Past year  |

Use time filters when freshness matters. For news, CVEs, or recent events,
`qdr:d` or `qdr:w` are often appropriate.

## Source types (`sources`)

Version 3.46.0 accepts strings or objects with a `type` field. Older servers
may require objects. Check the live schema.

| Entry                  | Returns                                                         |
| ---------------------- | --------------------------------------------------------------- |
| `{ "type": "web" }`    | Standard web search results (URL, title, description, position) |
| `{ "type": "news" }`   | News-focused results (URL, title, snippet, date, position)      |
| `{ "type": "images" }` | Image results (imageUrl, dimensions, source URL, position)      |

Combine sources in a single call:

```json
{ "sources": [{ "type": "web" }, { "type": "news" }] }
```

When using multiple sources, `limit` applies independently to each — so
`limit: 5` with two sources returns up to 10 results total.

If you need different `limit` values or different `scrapeOptions` per source
type, make separate calls.

## Category filters (`categories`)

| Category    | Scoped to                                         |
| ----------- | ------------------------------------------------- |
| `developer` | Developer Index                                   |
| `gov`       | Government Index                                  |
| `research`  | Academic sites: arXiv, Nature, IEEE, PubMed, etc. |
| `pdf`       | PDF documents across the web                      |

Categories can be combined: `categories: ["pdf", "research"]`.

## Scrape integration (`scrapeOptions`)

By default, search returns metadata only (no page content). To also retrieve
full page content from each result, add `scrapeOptions`:

```json
{
  "query": "Rust error handling patterns",
  "limit": 3,
  "scrapeOptions": {
    "formats": ["markdown"],
    "onlyMainContent": true
  }
}
```

This performs a scrape on each result URL. Every scrape option from
`firecrawl_scrape` is available here (formats, tags, waitFor, actions,
location, etc.).

**Credit impact.** Standard web search costs two credits per started group of
ten results. Add scraping charges for each scraped page and any extras.

### When to use scrapeOptions vs separate scrape calls

Use `scrapeOptions` in the search call when:

- You want content from all/most results
- You need the same scrape configuration for every result

Use separate `firecrawl_scrape` calls when:

- You only want to scrape specific results (based on title/description)
- Different results need different scrape parameters

## Response structure

### Without scrapeOptions

```json
{
  "data": {
    "web": [
      {
        "url": "https://example.com",
        "title": "Page Title",
        "description": "Page description snippet",
        "position": 1
      }
    ],
    "images": [ ... ],
    "news": [ ... ]
  }
}
```

### With scrapeOptions

Each web result additionally includes the scraped content in the requested
formats (e.g. `markdown`, `html`).

## Usage patterns

### Find recent articles on a topic

```json
{
  "query": "WebTransport browser support",
  "limit": 5,
  "tbs": "qdr:m",
  "scrapeOptions": { "formats": ["markdown"], "onlyMainContent": true }
}
```

### Search developer material

```json
{
  "query": "protobuf TypeScript runtime",
  "limit": 5,
  "categories": ["developer"]
}
```

### Search for academic papers

```json
{
  "query": "formal verification of concurrent Rust programs",
  "limit": 5,
  "categories": ["research"],
  "scrapeOptions": { "formats": ["markdown"] }
}
```

### Search with geographic context

```json
{
  "query": "best coffee roasters Edinburgh",
  "limit": 5,
  "location": "United Kingdom"
}
```
