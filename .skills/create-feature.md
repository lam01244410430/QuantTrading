# Create a feature

1. **Plan** by the [five layers](../AGENT.md). Read the relevant PRD and ADRs; define success, validation failures and the tests to run. Keep the offline and synthetic/paper boundaries explicit.
2. **Data and API:** when persistence changes, write the Alembic migration first and check keys, constraints and upgrade behavior. Implement FastAPI schemas, auth and error handling. Update the [API contract](../docs/api-contract.md) and regenerate `backend/openapi.json` with `python -m backend.export_openapi` for schema changes.
3. **BFF and UI:** add or update the same-origin route with server-only upstream access, request validation and CSRF checks for mutations. Wire the UI to that route using existing primitives and cover loading, empty, success and failure states.
4. **Verify:** use the relevant Compose backend tests, web typecheck/Vitest, and root pytest as applicable. Run the web build for build-affecting changes. Check migrations and deployment assumptions locally where affected, without deploying.
5. **Close:** use the [review checklist](code-review.md), update changed specs/ADRs, refresh `.memory/`, and append to `logs/session-history.md` in the same PR. Skip layers that do not require code changes rather than adding placeholder code.
