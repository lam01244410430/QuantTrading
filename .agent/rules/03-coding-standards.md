# Coding standards

- Follow neighboring conventions: `snake_case` in Python, `camelCase` for TypeScript functions and values, `PascalCase` for React components/types, and kebab-case component files. Keep modules focused; split unrelated behavior rather than imposing a fixed line limit.
- Keep the canonical engine and fixture isolated from service code. Reuse their contract rather than implementing different fill or fee semantics in the dashboard.
- Keep database changes in Alembic revisions. Put API validation in the backend schemas and enforce explicit boundary checks in BFF handlers; update the OpenAPI snapshot and contract for API changes.
- Keep secrets and private upstream calls server-side. Do not log request credentials or forward arbitrary headers. Use numeric/decimal values internally and follow the contract for serialized numbers and UTC timestamps.
- Add tests for changed behavior in the existing Python, Compose, or Vitest suites. Test failure paths as well as successful requests.
