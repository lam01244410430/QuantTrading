# 003 — Redis Streams over Pub/Sub for paper replay

**Status:** Accepted.

**Context:** A consumer can be offline or crash between delivery and committing a paper order. Ephemeral Pub/Sub fan-out cannot recover a missed delivery.

**Decision:** Relay PostgreSQL outbox rows to a Redis Stream and consume with a group, pending-entry reclaim and acknowledgement after the DB transaction. Use the outbox UUID for deduplication, not the stream entry ID.

**Consequences:** Delivery is at least once. The relay can republish, including after Redis loses a recent write; strategy deduplication and unique fills are mandatory. Persist exhausted invalid deliveries before acknowledging them. ARQ still handles backtests separately. See [synthetic paper replay](../docs/prd/synthetic-paper.md).
