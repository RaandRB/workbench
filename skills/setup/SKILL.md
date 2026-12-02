---
name: setup
description: "Set up the workbench loop in this project: decisions file, doc folders, a short CLAUDE.md section. Run once per project."
disable-model-invocation: true
model: sonnet
---

Goal: this project can run the loop (scope, research, record, design, brief, build, audit, spec) with the files the skills and the dashboard expect, and nothing more.

- Read what is there first: README.md, SPEC.md (or the closest equivalent), CLAUDE.md, the test setup, the code layout. Adapt to what the project already does well.
- Run `workbench init`: it creates docs/decisions.yaml (with the card format in comments), the docs/designs, briefs, builds, audits and notes folders, and the .gitignore line, and never overwrites.
- Stages and SPEC: if README.md already has `### <stage>` sections of `- [ ]` items and there is a SPEC.md (or the closest equivalent), adapt to them; ask before restructuring a README that tracks progress another way. If there are no stages or no spec yet, do not invent them: /workbench:frame writes them with the user.
- A deferred-work list in README.md (heading `Later` unless the project has one; it is `board.later` in docs/decisions.yaml), each item with a stable id (`L-1`).
- Find the command that runs one test file, and run it once to be sure it works. In a project with no code or tests yet, write `set by Stage 0` for the test command and the layout below; the spec step that closes Stage 0 fills them in.
- Add this section to CLAUDE.md (create it if missing; if a `## How work flows (workbench)` heading is already there, update it in place instead of adding a second), with the placeholders filled in. Keep it this short; it is read every session, and the skills already carry the rest.

```markdown
## How work flows (workbench)

Loop: `/workbench:frame` (once; again to add a stage) -> `scope` -> `record` -> `research` -> `record` -> `design` -> `brief` (I approve) -> `build` (a part per session) -> `audit` (I pick fixes) -> `build ... fix` -> next part -> `spec`. Dashboard: `workbench`, http://localhost:8765.

- Decisions live only in `docs/decisions.yaml`; SPEC and README cite card ids. `workbench check` must pass.
- One file name per piece of work across docs/designs, briefs, builds and audits.
- Deferred work goes on README's `## <later heading>` list with a stable id.
- Tests: <command for one test file>. While working, the files you touched; at a part's end, the suite without slow tests (a test over about 20 s gets a `slow` marker); the whole suite before a commit and in the audit. A known bug not being fixed gets an expected-failure marker citing a deferred-work id.
- Code lives in <layout>; imports go <direction>.
```

- Run `workbench check` until it passes.

Reply with what you created, the next step (/workbench:frame if the project has no stages yet, else /workbench:scope), and how to start the dashboard: `workbench` from the project root (add `--env CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` or any other variable the sessions should get).
