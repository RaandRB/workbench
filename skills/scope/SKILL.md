---
name: scope
description: "Propose the questions that must be decided before an area can be built, as draft cards on the decisions board."
argument-hint: "area, e.g. the import pipeline"
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: a short list of the questions that block building $ARGUMENTS, on the board for the user to prune. Not answers yet.

- Cards: `workbench card --list` (one line each: id, status, title, choice) and `workbench card <ids>` (those cards as written, with their line range in <root>/decisions.yaml); read and edit only those lines, never the whole file.
- Find what is left: <root>/charter.md (purpose and non-goals: a question outside them is not worth a card), the README stage checklist, open items in SPEC.md, decided cards (do not re-ask them), the `## Not yet decided` lists of designs and briefs, and the code that exists. When inspecting >3 files, gather the relevant sections in one `run_command` Python script instead of repeated `read_file` turns.
- Add each question to <root>/decisions.yaml as `status: draft` with id, group, title, question, a one-line `why` (what goes wrong if it is left undecided) and `depends`. Set `board.title` and `board.lede`.
- Few questions that block building beat many that do not. In your reply, name what you think is not worth a card and the default you would use, so the user can disagree.

Stop when the drafts are on the board (the dashboard's Decisions page renders the yaml on every request). The user keeps, drops, rewords and adds there, presses Send, then /workbench:record.
