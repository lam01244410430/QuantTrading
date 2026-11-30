# QuantTrading agent memory

Read these five layers in order at the start of a session:

| Layer | Read |
| --- | --- |
| 1. Rules | [Identity](.agent/rules/01-core-identity.md), [stack](.agent/rules/02-tech-stack.md), [standards](.agent/rules/03-coding-standards.md), [memory protocol](.agent/rules/04-memory-protocol.md) |
| 2. Working memory | [Active context](.memory/activeContext.md), [project brief](.memory/projectBrief.md), [system patterns](.memory/systemPatterns.md), [progress](.memory/progress.md), [known issues](.memory/knownIssues.md) |
| 3. Technical reference | The relevant PRD ([backtester](docs/prd/backtester.md), [paper replay](docs/prd/synthetic-paper.md), [dashboard](docs/prd/dashboard-auth.md)), [database](docs/architecture/database.md), [API](docs/architecture/api-spec.md), or design system ([complete](DESIGN.md), [short form](docs/ui-ux/design-system.md)) |
| 4. Workflows | [Feature](.skills/create-feature.md), [debugging](.skills/debug-workflow.md), and [review](.skills/code-review.md) as applicable |
| 5. Decisions and history | Relevant [ADRs](.adr/) and the latest [session log](logs/session-history.md) |

**Whenever the project advances, plan the work by affected layer before editing. Update `.memory/` and append to the session log alongside the project changes in the same PR.** Update rules, specs, workflows, and ADRs only where their contents change. This is a repository rule, not an assumption that an editor loads these files automatically.
