# Memory protocol

Before each task, read [AGENT.md](../../AGENT.md) and the working memory in its listed order. Consult current code, tests and the existing contract; fix stale memory rather than treating it as authority over the implementation.

When the project advances, make a brief plan by directory before editing:

1. `.agent/rules/`: identify constraints; update only if a lasting rule changes.
2. `.memory/`: record the goal, status and next step.
3. `docs/`: identify the affected feature/spec and its implementation paths and checks.
4. `.skills/`: use the relevant workflow; revise it only if the workflow itself changes.
5. `.adr/` and `logs/`: check existing decisions; record a new numbered ADR for a changed architectural choice and append the session outcome.

Before finishing, update [active context](../../.memory/activeContext.md) and [progress](../../.memory/progress.md); update the brief, patterns, or known issues if their facts changed. Append a dated entry with actor, changes and verification to [the session log](../../logs/session-history.md). Include memory and logs in the same PR as the work; do not defer them to a separate documentation pass. Record checks not run and unresolved items explicitly; never include secrets.
