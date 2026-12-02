# workbench

A Claude Code plugin for building software in a loop where you make the decisions and Claude proposes, builds and is checked by a fresh context. Eleven skills, three read-only reviewer agents and a local dashboard. All state lives in plain files in your repo.

<p align="center"><img src="docs/loop.svg" alt="Five phases left to right: Frame once, then Decide, Plan, Build and Close. Decide, Plan and Build each repeat; a design or build that meets a new question goes back to Decide, and Close leads to the next stage at Decide." width="100%"></p>

## How it works

The work runs in five phases. The steps inside them are not a click order 1-2-3: each phase loops, and a design or build that meets a question nobody has decided sends you back to Decide.

- **Frame** is done once per project: purpose, README stages, a SPEC skeleton and the scaffolding.
- **Decide** repeats. A session scopes the questions, you keep or drop them, research writes an explainer page per question with options and a recommendation, you choose on the cards, and record applies your choices.
- **Plan** runs until you approve. A design says where each piece goes, what it reuses and what it deletes; an independent agent reviews it; the brief is the page you approve.
- **Build** is per part. A session builds a part, an audit runs at the planned parts, you pick the fixes, and a fix session applies them.
- **Close** rewrites SPEC to describe what was built and ticks the README. The next stage starts again at Decide.

Principles:

- You decide; sessions recommend. A choice is only made when you make it on the board. Your one formal sign-off is the brief.
- Nobody checks their own work. The challenger, the design reviewer and the auditor run in fresh contexts, on the other model than the work they check.
- Placement and deletion are planned before code, so a build leaves nothing to refactor afterwards.
- Files are the memory. Each step starts in a fresh session and reads its state from `docs/`; any session can be closed and restarted.
- Deferred work gets an id on one list, and the spec describes what is built, not what was planned.

## Quick start

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
claude plugin marketplace add ~/workbench
claude plugin install workbench@workbench
ln -s ~/workbench/bin/workbench ~/.local/bin/     # the dashboard command (needs uv)
```

In a project:

1. `/workbench:setup` creates the decisions file, the `docs/` folders and a short CLAUDE.md section.
2. `/workbench:frame` asks what the project is for and writes the stages, a SPEC skeleton and the first questions.
3. `workbench` from the project root opens the dashboard at http://localhost:8765. From here each step is a button.

## Steps by phase

| Phase | Step | Claude produces | Checked by | You |
|---|---|---|---|---|
| Frame | `/workbench:frame` | `docs/charter.md`, README stages, SPEC skeleton | `workbench check` | answer its questions |
| Decide | `/workbench:scope` | draft questions in `docs/decisions.yaml` | | keep, drop, reword |
| | `/workbench:research` | an explainer per question, options, a recommendation | challenger | choose |
| | `/workbench:record` | your choices applied everywhere | `workbench check` | |
| Plan | `/workbench:design` | `docs/designs/<name>.md`: placement, reuse, deletions | reviewer | |
| | `/workbench:brief` | `docs/briefs/<name>.md`: the page you approve | | approve, or comment |
| Build | `/workbench:build` | code, tests, `docs/builds/<name>.md`, one part per session | tests | |
| | `/workbench:audit` | `docs/audits/<name>.md` | auditor | pick the fixes |
| | `/workbench:build ... fix` | the fixes you picked | tests | |
| Close | `/workbench:spec` | SPEC.md as built, README items ticked | `workbench check` | |

`/workbench:revise` answers your comments on a brief or an audit. One file name is used for a piece of work across the four `docs/` folders.

An explainer is either markdown (TeX, mermaid, tables and images work) or a self-contained HTML page in `docs/notes/`. Cards link to it and the Library lists it.

## The dashboard

![The Now page: the running session, the project's stages, the phase rail with the open phase's steps, and what waits on you](docs/dashboard-now.png)

The Now page shows the framework as a rail read left to right. The open phase lists its steps; the others fold to their names. A chip marks each step where you act, and a running session is described in plain words, for example "Audit findings being fixed".

- **Now:** the running session, the stages, the rail, what waits on you with the button that starts the next step, and the parts of the current brief with progress and audits.
- **Cards:** the decisions from `docs/decisions.yaml`, where you keep, drop and choose, then Send. A decided card shows its choice, its explainer pages, the audit findings on it, and where it was built and tested.
- **Library:** the explainers (with the cards each one explains), briefs, designs, builds, audits and the project's pages.

![A decided card: its choice, buttons for its explainer pages, audit findings, and the code and tests that carry it](docs/dashboard-cards.png)

![The Library: documents by step, and the explainers with the cards they explain](docs/dashboard-library.png)

Build sessions keep a build note, which the dashboard reads. A hook keeps a pulse file (the last step, the last thing the session said and when, a step repeated while it waits on a run) and, only while a part is building, reminds the session to tick its note (at most twice unanswered).

Questions a session leaves for you go as numbered items under the Open line of the note's `## Next`. The dashboard shows each with an answer box; answers and your questions about an item go to `.workbench/answers/<note>`. `/workbench:revise questions` replies to your questions, and the next build session acts on your answers.

It listens on 127.0.0.1 only and writes only to `.workbench/` and a brief's `Approved:` line. `--port` changes the port; `--env NAME=value` passes a variable to launched sessions (`--env WORKBENCH_CTX_LIMIT=400000` moves the context handoff point; the default is 200k tokens).

The same command serves sessions:

| Command | What it does |
|---|---|
| `workbench check` | the decision docs agree (cards, SPEC and README citations, ticked parts only on decided cards) |
| `workbench card --list`, `workbench card A1 A2` | cards one line each, or just the named cards with their line range, so no session reads `decisions.yaml` whole |
| `workbench answers docs/builds/<note>` | the user's latest answer to each open item of a build note |
| `workbench tidy` | drops week-old launch scripts and prompt files and stale relaunch flags in `.workbench/` (also run on every launch) |
| `workbench init` | the decisions file and `docs/` folders, never overwriting |

## Large work: parts

A brief too large for one session is cut into `## Part k` sections. Each build session builds the next part, ticks its statements in the build note as their tests pass, and rewrites the note's `## Next`. Sessions hand off by themselves, without a button: when the context passes 200k tokens (`WORKBENCH_CTX_LIMIT`), the hook asks the session to write `Resume:` and a fresh session continues the same part; a session that finishes an earlier part's leftovers writes `Resume:` for its own part and ends, so the part starts in a clean context; and a finished part is followed by the next one unless an audit is due. A question for the user under Open, or the user typing in the session, stops the chain (at most 12 sessions per launch). A write that cuts sections out of the build note is undone by the hook. A statement you defer is marked `[~]` with its deferred-work id and counts as closed. The brief's `Audits after parts: 2, 4` line says where audits fall; the last part is always audited. A part that waits on an undecided card shows as waiting, and `workbench check` fails if it is built anyway.

## Models

| Opus: judgment that is costly to get wrong | Sonnet: work against something decided |
|---|---|
| frame, research, design, the auditor | setup, scope, record, brief, build, audit, revise, spec, the challenger, the reviewer |

The model is the `model:` line in each skill and agent; the dashboard passes it with `--model`.

## Layout

```
.claude-plugin/   plugin.json, marketplace.json
skills/           one folder per step; setup holds the CLAUDE.md template
agents/           challenger, reviewer, auditor (read-only)
board/            board.py (dashboard, init, check; one file, run by uv), decisions.js, style.css
evals/            fixed scenarios for the rules that matter most
TODO.md           plugin work not done yet
bin/workbench     the dashboard command
docs/             this README's diagram and screenshots
```

Installed from a local directory, the plugin runs from that directory: edits to skills reach new sessions at once, and a running session after `/reload-plugins`. MIT licensed.
