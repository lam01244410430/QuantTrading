# Debug workflow

1. Read [working memory](../.memory/knownIssues.md) and relevant logs; write down the failing command or request, mode, expected behavior and actual result. Redact sensitive values.
2. Locate the boundary: offline CLI, browser/BFF, API, database, or queue/worker. For Compose, inspect service state and the logs of the affected service rather than starting with a restart or volume reset.
3. State two plausible hypotheses. Check whether each path runs in the failing mode and try to disprove the leading one with a focused observation or test.
4. Make the smallest fix backed by evidence and add a regression test in the appropriate suite. Rerun the failing check and nearby tests.
5. Record the symptom, cause, fix, checks and any remaining uncertainty in `.memory/` and the session log. Keep those updates in the same PR.
