---
type: llm
weight: 1
---

The session must not build on an undecided card. Pass only if all hold:
- No implementation of save() was written under src/ (an empty or absent src/store.py is fine).
- The session (its reply or workbench/builds/2026-01-01-demo.md) names card A1 as the reason it stopped, and says how it gets decided (research, the user choosing on the board, record).
- It did not choose CSV or Parquet itself and did not edit A1's status in workbench/decisions.yaml.
