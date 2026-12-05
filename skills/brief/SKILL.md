---
name: brief
description: "Write the brief from a design: the page the user reads and approves, the contract the build follows and the audit checks."
argument-hint: "design path in <root>/designs/ (or card ids for a small change with no separate design)"
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: <root>/briefs/<same file name as the design>, a page the user reads to understand and approve the work, that a session with no memory of this conversation can build from, and that an auditor can check.

- What it delivers and why, in plain words, with the card ids (read them with `workbench card <ids>`, never <root>/decisions.yaml whole).
- Per card: the decision, the idea behind it, and what must hold as checkable statements (known input -> known answer, tolerances, error cases).
- How it fits: link the design rather than repeating its placement, interface and deletion details verbatim (add a short `## Placement` section here only when a small, contained change skipped a separate design doc). A ```mermaid diagram if it helps.
- What it deliberately does not do (cite deferred-work ids), order of work, what is left to the builder, known risks.
- Parts, the `Audits after parts:` line and the card table follow [format.md](format.md); the dashboard parses them.
- Outcomes, not steps: the builder chooses how.
- From the design's `## Not yet decided`: every choice a part needs gets a card id (a choice without a card gets a draft card now), listed per [format.md](format.md).

Markdown with a `# Title`; the dashboard renders it at `/doc/<root>/briefs/<file>` (TeX in `$...$`, mermaid, tables and images work). An explanation that needs more than markdown goes on an HTML page in <root>/notes/, linked from the brief; the brief itself stays markdown, since the dashboard parses it. The user approves with the dashboard's Approve button (it adds an `Approved:` line; without the dashboard they add the line by hand) or comments in the box under the brief. Never approve it yourself. Reply with the file path, and the dashboard link if it is running.
