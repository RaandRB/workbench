---
name: revise
description: "Answer the user's comments on a brief, picks and questions on an audit, or questions in a build note's Open list."
argument-hint: "[audit|questions] brief path in <root>/briefs/"
disable-model-invocation: true
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Answer the user's comments on a brief. They are in .workbench/comments/<brief file name> (the dashboard renders it at `/doc/.workbench/comments/<file>`). No brief path given, or no comments file: ask which brief; do not guess.

For each `## Comment` not yet followed by a `## Reply`: answer a question in plain words, and make a requested change in the brief (and the design, if it changes the plan). A change that would reverse a decided card is not made here: say so and point to the board.

Append one `## Reply YYYY-MM-DD HH:MM` after the last comment with the answers and what changed, linking sections of the brief. Reply with the thread's link.

If the first argument is `audit`, read [audit.md](audit.md) and follow it instead of the above. If it is `questions`, read [questions.md](questions.md) and follow it instead.
