---
name: spec
description: "Close a piece of work: make SPEC and README describe what was built for this brief."
argument-hint: "brief path in docs/briefs/"
disable-model-invocation: true
model: sonnet
---

Goal: SPEC.md describes what this brief built as it is, readable without the briefs, notes and build logs behind it.

- Rewrite the SPEC sections the brief touched from plan to as-built: what it does, inputs and outputs, where it lives, the tests that pin it. Cite card ids; keep it short.
- If this work settled something CLAUDE.md's workbench section leaves as `set by Stage 0` (test command, code layout, import direction), fill it in.
- Tick the README checklist items the build delivered. Anything deferred goes on the README's deferred-work list with the next id.
- List docs/notes and experiments/ files this work made obsolete; delete them only if the user agrees.
- Run `workbench check` until it passes.
- Add `Spec updated: YYYY-MM-DD` under the brief's title; that closes the work on the dashboard.

Reply with the SPEC sections you changed.
