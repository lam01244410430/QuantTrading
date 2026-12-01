# ADR 008: Advisory knowledge retrieval with Vertex AI

- Status: Accepted
- Date: 2026-12-02

## Context

QuantTrading needs a research library that can ingest public pages, retrieve
relevant passages, and answer users with citations. The assistant must remain
advisory and must never control paper orders, strategy bots, or risk settings.
Firecrawl and GCP credentials are optional during development and unavailable
in the initial implementation environment.

## Decision

- Scrape HTTPS sources through Firecrawl REST v1, storing Markdown-derived
  chunks and source metadata in PostgreSQL.
- Store 768-dimensional Vertex AI embeddings in pgvector and search with a
  cosine-distance HNSW index.
- Use the Google Gen AI SDK's Vertex client for `RETRIEVAL_DOCUMENT` and
  `RETRIEVAL_QUERY` embeddings and Gemini generation. Pin SDK 2.3.0 to retain
  the brief's `vertexai=True` client configuration.
- Default to the 768-dimensional `text-multilingual-embedding-002` model for
  Vietnamese questions over mostly English sources.
- Record the embedding model per source. A matching Markdown hash can reuse
  chunks only while the configured embedding model is unchanged; retrieval
  excludes vectors from older models.
- Run ingestion and weekly recrawls through ARQ with per-source generations so
  stale overlapping jobs cannot overwrite newer results. Serve authenticated
  source management, query, status and history endpoints.
- Keep the system prompt read-only: it receives numbered untrusted passages,
  answers only from them, cites its evidence, and explicitly rejects trading
  advice and order/bot actions. Model output is rendered as plain text.
- Treat external credentials as optional configuration. Firecrawl API key,
  Vertex project, region and model names are read from backend settings. When
  `deploy/gcp-wif.json` exists, production Compose mounts it read-only for API
  and worker containers and sets ADC and project environment values; no
  service-account key is created or committed.

## Consequences

- Sources, chunks and query history are durable in PostgreSQL. pgvector is
  enabled with `CREATE EXTENSION IF NOT EXISTS vector`.
- Fake Firecrawl/Vertex clients cover tests without credentials. Missing keys
  and projects produce explicit unavailable errors; no-key status remains
  visible to admins.
- `text-multilingual-embedding-002` is 768-dimensional, so the pgvector column
  and HNSW index remain unchanged. Source model identity keeps the existing
  vectors from being queried after a model change.
- Current Google Gen AI SDK documentation describes `vertexai` as a legacy
  alias for the newer `enterprise` flag; the pinned 2.3.0 SDK supports the
  `vertexai=True` constructor in the brief.
- No LLM-generated output reaches order, bot, or risk-control mutation code.
