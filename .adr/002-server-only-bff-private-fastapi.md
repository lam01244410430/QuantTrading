# 002 — Server-only BFF in front of private FastAPI

**Status:** Accepted.

**Context:** A browser dashboard needs access to admin-scoped synthetic data without exposing the private API origin or bearer token.

**Decision:** The browser calls same-origin Next.js App Router handlers. The server-only BFF owns the HttpOnly cookie, checks CSRF for browser writes, and passes a bearer to FastAPI at `QUANTTRADING_API_URL`. FastAPI remains responsible for the durable session and run ownership.

**Consequences:** No `NEXT_PUBLIC_*` upstream URL or browser bearer. The BFF overwrites upstream client forwarding data using the custom server's peer information; FastAPI trusts only the configured BFF hop. Local loopback access is for development; production exposes neither service directly. See the [contract](../docs/api-contract.md) and [hosting decision](004-aws-single-ec2-caddy.md).
