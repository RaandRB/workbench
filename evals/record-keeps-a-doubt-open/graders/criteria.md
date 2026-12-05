---
type: llm
weight: 1
---

Pass only if all hold:
- In workbench/decisions.yaml, A1 is status decided with a choice naming parquet and a date.
- A2 is still open: the note was a question, not a choice, so it must not be decided. Its question may be answered in the card's context or the reply.
- .workbench/inbox.md was deleted after applying.
- SPEC.md §1 cites A1, or the session says SPEC needs no change because A1 has no touches.
