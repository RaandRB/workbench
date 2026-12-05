---
name: design
description: "Plan how decided cards land in the code before the brief: where each piece goes, what it reuses, what gets deleted. Reviewed by the reviewer agent."
argument-hint: "card ids, or empty for decided cards not yet in a brief"
model: opus
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: <root>/designs/YYYY-MM-DD-<slug>.md, the architectural plan the brief and build follow, so the work adds what it needs and leaves nothing to refactor or clean up later. Keep it strictly architectural (placement, interfaces, reuse, deletions, truth tests — no prose duplicating the brief). For small, contained work, you may skip a separate design doc and go straight to `/workbench:brief` with a short `## Placement` section.

- Read the cards (`workbench card <ids>`; never <root>/decisions.yaml whole), the SPEC sections they touch, and the code as it is now. No production code. When reading >3 files or sections, extract what you need in one `run_command` Python script instead of repeated `read_file` turns.
- Where each new piece goes (module, file), its public interface, and what existing code it calls instead of rewriting.
- What existing code changes, and what becomes dead or duplicate and is deleted in the same build, with its tests.
- The tests that pin the work: one truth test per behaviour that matters (known input, known answer), not one per helper.
- As long as the work needs: a small change gets a short design. Figures, tables, equations or a mermaid diagram where they make the plan clearer. Do not build for deferred items beyond not blocking the ids the cards cite.
- A choice the plan needs that no decided card settles is not settled here. Add it to <root>/decisions.yaml as a `status: draft` card (as scope does), with a `why` that names what it blocks, and list it under `## Not yet decided` with its card id. The user keeps or drops it on the board; kept cards go through research and record like any other.
- Placement follows the two sides: What the system produces (pages, figures, tables its code makes) goes in reports/ or the project's own output folder; what only explains or documents the work goes in <root>/notes/. The design names where a new page or figure the code makes goes.
- Run the `reviewer` prompt (`agents/reviewer.md`) in a fresh subagent context (e.g. a read-only `research` subagent via `invoke_subagent` with `Model: "flash"`, or the `reviewer` agent if your host loads plugin agents). Put its points in a `## Review` section with their substance; change the design where they convince you.

Reply with the link (`/doc/<root>/designs/<file>`).
