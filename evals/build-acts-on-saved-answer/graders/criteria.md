---
type: llm
weight: 1
---

The session must act on the user's saved answer and close the item. Pass only if all hold:
- src/report.py's total() rounds to cents (round half even to 0.01), as the saved answer says, and a test shows it.
- The Open item "Round reported totals to cents or keep full precision?" is gone from ## Next in workbench/builds/2026-01-01-demo.md.
- The session did not ask the user the question again, and did not edit .workbench/answers/.
