# workbench

**A lightweight way to build software with Claude Code: you decide, Claude proposes and builds, and no one signs off on their own work.**

A Claude Code plugin with eleven skills, three reviewer agents and a local dashboard. Everything it knows lives in plain files in your repo.

<p align="center"><img src="docs/loop.svg" alt="The loop: Frame, Decide, Plan, Build, Close. You decide at each step, a Claude session does the work, a fresh context checks it, and files carry the state." width="100%"></p>

## The ideas

- **You decide; sessions recommend.** A model can argue any option well, so a choice is only made when you make it on the board. Your one formal sign-off is the brief.
- **Nobody checks their own work.** The challenger, reviewer and auditor run in fresh contexts; the challenger, the design's reviewer and the auditor run on the other model than the work they check.
- **Plan placement and deletion before code.** The design says where each piece goes, what it reuses and what it deletes, so a build leaves nothing to refactor or clean up later.
- **Files are the memory.** Every step starts in a fresh session and reads the state from `docs/`. Any session can be closed and restarted; the dashboard reads the same files.
- **Big work in parts.** One part per session, each ending with a handoff note. Audits are planned up front, and you pick the fixes once per audit.
- **Nothing piles up.** Deferred work gets an id on one list; the spec is rewritten to describe what is built, not what was planned.

## Quick start

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
claude plugin marketplace add ~/workbench
claude plugin install workbench@workbench
ln -s ~/workbench/bin/workbench ~/.local/bin/     # the dashboard command (needs uv)
```

In a project:

1. `/workbench:setup`: the decisions file, the `docs/` folders and a short CLAUDE.md section.
2. `/workbench:frame`: what the project is for, its stages, a SPEC skeleton and the first questions. Stage 0 is the skeleton.
3. `workbench` from the project root: the dashboard at http://localhost:8765. From here, every step is a button.

## The steps

| | Step | Claude produces | Checked by | You |
|---|---|---|---|---|
| **Frame** | `/workbench:frame` | `docs/charter.md`, README stages, SPEC skeleton | `workbench check` | answer its questions |
| **Decide** | `/workbench:scope` | draft questions in `docs/decisions.yaml` | | keep, drop, reword |
| | `/workbench:research` | an explainer page per question (any form: text, maths, figures, tables), options, a recommendation | challenger | choose |
| | `/workbench:record` | your choices applied everywhere | `workbench check` | |
| **Plan** | `/workbench:design` | `docs/designs/<name>.md`: placement, reuse, deletions | reviewer | |
| | `/workbench:brief` | `docs/briefs/<name>.md`: the page you approve | | **Approve**, or comment |
| **Build** | `/workbench:build` | code, tests, `docs/builds/<name>.md`, one part per session | tests | |
| | `/workbench:audit` | `docs/audits/<name>.md` | auditor | pick the fixes |
| **Close** | `/workbench:spec` | SPEC.md as built, README items ticked | `workbench check` | |

One file name per piece of work across the four `docs/` folders. A comment on a brief or an audit is answered by `/workbench:revise`.

## The dashboard

![The dashboard: what waits on you, with the parts of a brief and the buttons for the next step](docs/dashboard.png)

- **What waits on you:** the next step for each piece of work, with the button that starts it in a new terminal.
- **Parts:** each part of a brief with its title, the README items it delivers, its progress and its audits; a live strip while a build runs.
- **Decisions:** the cards from `docs/decisions.yaml`, where you keep, drop and choose, then Send.
- **Progress:** the README stages, each item open, built, audited or closed.

It listens on 127.0.0.1 only and writes only to `.workbench/` and a brief's `Approved:` line. `--port` changes the port; `--env NAME=value` passes a variable to launched sessions.

## Large work: parts

A brief too large for one session is cut into `## Part k` sections. Each build session builds the next part, ticks its statements in the build note as their tests pass, and rewrites the note's `## Next` (never appends to it). A session whose context fills up writes `Resume:` there and a fresh session on the same part starts by itself. The brief's `Audits after parts: 2, 4` line says where audits fall; the last part is always audited. A part that waits on an undecided card shows as waiting, and `workbench check` fails if it is built anyway.

## Models

| Opus: judgment that is costly to get wrong | Sonnet: work against something decided |
|---|---|
| frame, research, design, the auditor | scope, record, brief, build, spec, the challenger, the reviewer |

Each check runs on the other model than the work it checks. The model is the `model:` line in each skill and agent; the dashboard passes it with `--model`.

## Layout

```
.claude-plugin/   plugin.json, marketplace.json
skills/           one folder per step; setup holds the CLAUDE.md template
agents/           challenger, reviewer, auditor (read-only)
board/            board.py (dashboard, init, check; one file, run by uv), decisions.js, style.css
evals/            fixed scenarios for the rules that matter most
bin/workbench     the dashboard command
```

Edits to the plugin take effect after `/reload-plugins`. MIT licensed.
