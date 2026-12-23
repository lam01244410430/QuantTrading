# 004 — AWS single EC2 with Caddy

**Status:** Accepted.

**Context:** The synthetic/paper stack needs TimescaleDB and a BFF that observes the real TCP socket peer to determine client identity for login throttling. The owner reports that the target instance moved to `ap-southeast-1` (Singapore).

**Decision:** Use single-host AWS EC2 with Docker Compose and encrypted EBS, with Caddy providing automatic TLS. Do not use RDS because it does not provide the required TimescaleDB extension. Do not host the BFF on Vercel because the custom BFF server needs the real socket peer. This supersedes the earlier Vercel/VPS proposal in [rollout architecture](../docs/architecture.md#production-gates-and-hosting-not-provisioned).

**Consequences:** Only Caddy publishes ports 80/443. It is the only trusted forwarded-header source for the BFF in the default production configuration; the BFF overwrites upstream `X-Forwarded-For` and is the only trusted forwarding hop for FastAPI. Keep app/data services private, keep Secure cookies, use SSM for host access, and follow the [AWS deploy and backup guide](../docs/deploy-aws.md). A single host is not highly available. The recipe includes encrypted S3 backups; CI rehearses the logical restore procedure in a scratch database, but that is not evidence of a running production service or restoration of a particular production backup object/host.
