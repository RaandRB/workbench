---
name: audit
description: "Independent check of the parts built since the last audit, by the auditor agent; reports, does not fix."
argument-hint: "brief path, and a git range (default: the last audited commit to HEAD)"
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: a check of the build by a context, and a model, that did not write it.

- What it covers: the parts built since the last `## Audit after part k` in <root>/audits/<same file name as the brief>, up to the last part the build note shows done. The brief's `Audits after parts:` line says where audits are planned (the last part always); the user may also ask for one sooner.
- First run the whole suite, slow tests included, once (in the background if it is long), and keep its summary: failures, xfails, the slowest tests. Auditors never rerun it.
- Run the `auditor` prompt (`agents/auditor.md`) in a fresh subagent context with read and test-execution access (e.g. via `invoke_subagent` with `Model: "inherit"`, or the `auditor` agent if your host loads plugin agents), giving it the suite's summary, the brief, its design and build note (same file name in <root>/designs/ and <root>/builds/), those parts, their card ids and the git range ($ARGUMENTS; default: from the `Range:` commit of the last `## Audit after part k` to HEAD, or from the merge-base with the default branch (`git symbolic-ref refs/remotes/origin/HEAD`, else main or master) for the first audit).
- More than two parts to cover (audits were skipped): call the auditor once per part, in parallel, each with that part's statements and the design's section for it, so its finding cap applies per part. Append the reports under one heading, a `### Part k` each.
- Append its report unedited to the audit file under `## Audit after part k` (k: the last part it covers), then a line `Range: <sha>..<sha>` (the commits it covered) and a short `### What I would fix` section: which findings you would fix and why, and which are not worth it, by id. The user picks. The report keeps the format in agents/auditor.md (`Covers parts`, `Verdict:`, severity headings, ids like `M2`): the dashboard's audit view reads it.
- Fix nothing here: fixes are the Fix session (`/workbench:build <brief> fix`), run after the user picks, before the next part. After fixes, a second audit only if the user asks, and only of the fix diff.

Reply with the link and the count of findings by severity.
