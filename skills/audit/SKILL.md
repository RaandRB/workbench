---
name: audit
description: "Independent check of the parts built since the last audit, by the auditor agent; reports, does not fix."
argument-hint: "brief path, and a git range (default main...HEAD)"
disable-model-invocation: true
model: sonnet
---

Goal: a check of the build by a context, and a model, that did not write it.

- What it covers: the parts built since the last `## Audit after part k` in docs/audits/<same file name as the brief>, up to the last part the build note shows done. The brief's `Audits after parts:` line says where audits are planned (the last part always); the user may also ask for one sooner.
- First run the whole suite, slow tests included, once (in the background if it is long), and keep its summary: failures, xfails, the slowest tests. Auditors never rerun it.
- Give the `auditor` agent the suite's summary, the brief, its design and build note (same file name in docs/designs/ and docs/builds/), those parts, their card ids and the git range ($ARGUMENTS, default `main...HEAD`).
- More than two parts to cover (audits were skipped): call the auditor once per part, in parallel, each with that part's statements and the design's section for it, so its finding cap applies per part. Append the reports under one heading, a `### Part k` each.
- Append its report unedited to the audit file under `## Audit after part k` (k: the last part it covers), then a short `### What I would fix` section: which findings you would fix and why, and which are not worth it, by id. The user picks. The report keeps the format in agents/auditor.md (`Covers parts`, `Verdict:`, severity headings, ids like `M2`): the dashboard's audit view reads it.
- Fix nothing here: fixes are the Fix session (`/workbench:build <brief> fix`), run after the user picks, before the next part. After fixes, a second audit only if the user asks, and only of the fix diff.

Reply with the link and the count of findings by severity.
