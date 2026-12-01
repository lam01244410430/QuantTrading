# Knowledge library and advisory RAG

## Goal

Let authenticated maintainers add public research pages, search their extracted
content, and receive concise, cited educational answers. This feature is
advisory only and is separate from every paper-order, bot, risk-control, and
backtest execution path.

## User experience

- The dashboard has a Knowledge top-level tab alongside Trade and Backtest.
- Its status bar reports whether Firecrawl and Gemini (Vertex AI) are configured,
  plus ready-source and chunk counts.
- An admin can ask a 3–1000 character question. The answer is plain text, with
  `[n]` links to numbered citation cards containing title, domain, snippet, and
  an external source link.
- The UI displays the education/no-orders disclaimer and the authenticated
  account's recent query history.
- A source table shows URL, title, ingestion status, chunk count and last crawl,
  with recrawl and delete actions.
- Adding a source is disabled when Firecrawl is not configured, with a setup
  hint. Only public HTTPS URLs up to 2048 characters are accepted; IP literals,
  `localhost`, and `*.local` hosts are rejected. Fragments are removed and an
  empty path is normalized to `/`.

## Ingestion and retrieval

- Firecrawl REST v1 scrapes Markdown with `onlyMainContent=true`. HTTP 429 and
  5xx responses requeue ingestion up to three times with `Retry-After` (capped
  at 30 seconds) or deferred 2/4/8-second backoff; workers do not sleep during
  retries. Exhaustion marks the source `scrape_failed`. HTTP 403 maps to
  `source_blocked`; other scrape failures, empty pages, and an absent API key
  retain distinct error codes.
- Markdown is split at headings and paragraphs into chunks up to 1200
  characters with about 150 characters of overlap. Short chunks under 40
  characters are discarded; a source is capped at 200 chunks.
- `google-genai` uses Vertex AI with `RETRIEVAL_DOCUMENT` and
  `RETRIEVAL_QUERY` embedding task types. Embeddings are 768-dimensional and
  sent in batches of at most 16 to remain within the model's request token
  budget. The source stores the embedding model; unchanged Markdown reuses
  embeddings only when that model still matches. Retrieval and status counts
  exclude sources embedded with a different model. Ask and chunk counts keep
  using matching stored chunks while a recrawl is pending, ingesting or failed;
  `sources_ready` remains limited to ready sources.
- A weekly ARQ job enqueues ready sources not crawled in the last six days,
  Sunday at 03:00 UTC, so a crawl that finished shortly after the previous
  Sunday's run still qualifies. Per-source ingestion generations prevent older
  overlapping jobs from overwriting newer results. Jobs are staggered by 90
  seconds; an enqueue failure for one source does not stop the remaining batch.
- Asking retrieves at most six current-model chunks by cosine distance. The
  model receives the exact system policy in the backend module, numbered
  context, and question. Citations include one-based number, source ID, URL,
  title, and the first 240 characters of the chunk.
- If no matching-model chunks exist, the system returns the fixed Vietnamese
  no-knowledge answer without an LLM call. Questions are limited to 20 per user
  per 10-minute Redis fixed window; history is stored in PostgreSQL.
- The Knowledge Ask BFF allows 60 seconds for Vertex generation; other backend
  requests retain the standard 15-second timeout.

## Configuration

| Variable | Default / behavior |
| --- | --- |
| `QT_FIRECRAWL_API_KEY` | Optional. Source addition/recrawl returns `firecrawl_unavailable` when absent. |
| `QT_GCP_PROJECT` | Optional. Vertex is unavailable until configured. |
| `QT_VERTEX_LOCATION` | `global` |
| `QT_GEMINI_MODEL` | `gemini-3-flash-preview` |
| `QT_EMBEDDING_MODEL` | `text-multilingual-embedding-002` (768 dimensions) |
| `GOOGLE_APPLICATION_CREDENTIALS` | Workload Identity Federation credential-config JSON path; never a service-account key. Production mounts `deploy/gcp-wif.json` read-only only if it exists. |

Credentials are not required for unit tests; Firecrawl and Vertex clients are
replaceable by fakes. Missing configuration fails cleanly and does not disable
the rest of the dashboard.

## API and persistence

See the [API contract](../api-contract.md#knowledge-base-and-advisory-rag) and
[database schema](../architecture/database.md). Migration `0009_knowledge`
creates `knowledge_sources`, `knowledge_chunks` and `knowledge_queries` using
pgvector's 768-dimensional type and HNSW cosine index. Every endpoint is
authenticated; request bodies reject extra fields.

## Safety and limits

The LLM is research assistance, not financial advice. The prompt treats
retrieved passages as untrusted text, limits answers to those passages, requires
inline citations, prohibits asset-specific buy/sell/hold advice and price
predictions, and says the LLM cannot place, modify or cancel orders or bots.
Application code exposes no LLM action tools and no path from model output to
orders, bots, or risk settings. No exchange keys or live/testnet order paths
are used.

The default `text-multilingual-embedding-002` is selected for Vietnamese
questions over mostly English sources and preserves the 768-dimension schema.
