---
name: record
description: "Apply what the user marked on the decisions board (.workbench/inbox.md, or pasted text) to the repo."
disable-model-invocation: true
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: the repo says what the user decided, everywhere, and nothing more.

- Cards: `workbench card --list` (one line each: id, status, title, choice) and `workbench card <ids>` (those cards as written, with their line range in <root>/decisions.yaml); read and edit only those lines, never the whole file.
- Read .workbench/inbox.md (or the text the user pasted). Say its timestamp and summarise it before changing anything.
- Drafts: DROP deletes the card; KEEP adds `kept: YYYY-MM-DD` and leaves it a draft for research. Rewordings and "Questions to add" become draft edits or new drafts.
- Choices: `status: decided`, `choice: "key, short label (YYYY-MM-DD)"`, `supersedes` (exact phrases the choice makes wrong anywhere in README, SPEC or <root>/*.md), `touches` (SPEC sections that must cite the card). Fix those places.
- A note that is a doubt or a question is not a decision: answer it in the card's `context` and leave the card open. Unmarked cards stay as they are.
- Run `workbench check` until it passes.

Then delete .workbench/inbox.md (history.md keeps a copy). Finish with a few lines: what was decided, what is still open, what you changed.
