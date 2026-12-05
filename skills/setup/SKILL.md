---
name: setup
description: "Set up the workbench loop in this project: the workbench folder with its decisions file and document folders, and a short AGENTS.md (or CLAUDE.md) section. Run once per project."
model: sonnet
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: this project can run the loop (scope, research, record, design, brief, build, audit, spec) with the files the skills and the dashboard expect, and nothing more.

- Read what is there first: README.md, SPEC.md (or the closest equivalent), AGENTS.md (and CLAUDE.md if present), the test setup, the code layout. Adapt to what the project already does well.
- Run `workbench init`: it creates the workbench folder `workbench/` (the `<root>`; `workbench init --root <name>` picks another name, kept as `board.root`) with decisions.yaml (the card format in comments) and the designs, briefs, builds, audits and notes folders, plus the .gitignore line for the runtime folder `.workbench/`, and never overwrites. Everything the workbench writes lives under `<root>/`; nothing of it goes in the project's own docs/ or reports/. A project that already has docs/decisions.yaml uses the old layout: say so, and offer `workbench migrate --dry-run`, then `workbench migrate` on a clean tree, to move it into `workbench/`.
- Two sides, kept apart: the project (SPEC.md, README.md, code, tests, data, its own docs/ such as a system map, set as `board.map`, and reports/, set as `board.reports`) and the workbench (`<root>/`). What the system produces (pages, figures, tables its code makes) goes in reports/ or the project's own output folder; what only explains or documents the work goes in <root>/notes/.
- Stages and SPEC: if README.md already has `### <stage>` sections of `- [ ]` items and there is a SPEC.md (or the closest equivalent), adapt to them; ask before restructuring a README that tracks progress another way. If there are no stages or no spec yet, do not invent them: /workbench:frame writes them with the user.
- A deferred-work list in README.md (heading `Later` unless the project has one; it is `board.later` in <root>/decisions.yaml), each item with a stable id (`L-1`).
- Find the command that runs one test file, and run it once to be sure it works. In a project with no code or tests yet, write `set by Stage 0` for the test command and the layout below; the spec step that closes Stage 0 fills them in.
- Add this section to `AGENTS.md` (primary for Antigravity; if `CLAUDE.md` is already present or the project uses Claude Code, update `CLAUDE.md` as well or instead). Create the file if missing; if a `## How work flows (workbench)` heading is already there, update it in place instead of adding a second, with the placeholders filled in (`<root>` written as the actual folder, e.g. `workbench`). Keep it this short; it is read every session, and the skills already carry the rest.

```markdown
## How work flows (workbench)

Loop: `/workbench:frame` (once; again to add a stage) -> `scope` -> `record` -> `research` -> `record` -> `design` -> `brief` (I approve) -> `build` (a part per session) -> `audit` (I pick fixes) -> `build ... fix` -> next part -> `spec`. Dashboard: `workbench`, http://localhost:8765.

- Decisions live only in `<root>/decisions.yaml`; SPEC and README cite card ids. `workbench check` must pass.
- The workbench's files live under `<root>/` (designs, briefs, builds, audits, notes); one file name per piece of work across designs, briefs, builds and audits.
- What the system produces goes in reports/ (or <output folder>); what only explains or documents the work goes in `<root>/notes/`.
- Deferred work goes on README's `## <later heading>` list with a stable id.
- Every part also: <a generated page to rebuild, a command to run, or `nothing`>; put each such command in `board.checks` of `<root>/decisions.yaml` so `workbench check` runs it.
- Tests: <command for one test file>. While working, the files you touched; at a part's end, the suite without slow tests (a test over about 20 s gets a `slow` marker); the whole suite before a commit and in the audit. A known bug not being fixed gets an expected-failure marker citing a deferred-work id.
- Code lives in <layout>; imports go <direction>.
```

- Run `workbench check` until it passes.

Reply with what you created, the next step (/workbench:frame if the project has no stages yet, else /workbench:scope), and how to start the dashboard: `workbench` from the project root (pass `--agent agy|claude` or `--env KEY=VALUE` as needed).
