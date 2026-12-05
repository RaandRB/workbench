# workbench: reference

Everything the README used to hold, moved here unchanged except for paths. The picture of the loop is [overview.html](overview.html); the README has the install steps and the command list.

A plugin for Antigravity (`agy`) and Claude Code for building software in a loop where you make the decisions and the agent proposes, builds and is checked by a fresh context. Eleven skills, three reviewer agents (no edit tools) and a local dashboard. All state lives in plain files in your repo.

<p align="center"><img src="loop.svg" alt="Five phases left to right: Frame once, then Decide, Plan, Build and Close. Decide, Plan and Build each repeat; a design or build that meets a new question goes back to Decide, and Close leads to the next stage at Decide." width="100%"></p>

## How it works

The work runs in five phases. The steps inside them are not a click order 1-2-3: each phase loops, and a design or build that meets a question nobody has decided sends you back to Decide.

- **Frame** is done once per project: `/workbench:setup` creates the folders and the CLAUDE.md section, then `/workbench:frame` writes the purpose, README stages and a SPEC skeleton (again later to add a stage).
- **Decide** repeats. A session scopes the questions, you keep or drop them, research writes an explainer page per question with options and a recommendation, you choose on the cards, and record applies your choices.
- **Plan** runs until you approve. A design says where each piece goes, what it reuses and what it deletes; an independent agent reviews it; the brief is the page you approve.
- **Build** is per part. A session builds a part, an audit runs at the planned parts, you pick the fixes, and a fix session applies them.
- **Close** rewrites SPEC to describe what was built and ticks the README. The next stage starts again at Decide.

Principles:

- You decide; sessions recommend. A choice is only made when you make it on the board. Your one formal sign-off is the brief.
- Nobody checks their own work. The challenger, the design reviewer and the auditor run in fresh contexts, normally on the other model than the work they check (a part marked `Model: opus` is built and audited on opus; start its audit and fix on sonnet yourself if you want the other model).
- Placement and deletion are planned before code, so a build leaves nothing to refactor afterwards.
- Files are the memory. Each step starts in a fresh session and reads its state from the `workbench/` folder; any session can be closed and restarted.
- Deferred work gets an id on one list, and the spec describes what is built, not what was planned.

## Quick start

**Antigravity (`agy`):**

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
mkdir -p ~/.gemini/config/plugins
ln -s ~/workbench ~/.gemini/config/plugins/workbench   # or .agents/plugins/workbench per project
ln -s ~/workbench/bin/workbench ~/.local/bin/          # the dashboard command (needs uv)
```

**Claude Code:**

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
claude plugin marketplace add ~/workbench
claude plugin install workbench@workbench
ln -s ~/workbench/bin/workbench ~/.local/bin/          # the dashboard command (needs uv)
```

In a project:

1. `/workbench:setup` creates the `workbench/` folder (the decisions file and the document folders) and a short `AGENTS.md` (or `CLAUDE.md`) section.
2. `/workbench:frame` asks what the project is for and writes the stages, a SPEC skeleton and the first questions.
3. `workbench` from the project root opens the dashboard at http://localhost:8765. From here each step is a button. The dashboard defaults to `agy` when `agy` is on PATH, else `claude`; override with `--agent agy|claude` or `WORKBENCH_AGENT=agy|claude`.

## Steps by phase

| Phase | Step | Claude produces | Checked by | You |
|---|---|---|---|---|
| Frame | `/workbench:setup`, then `/workbench:frame` | `workbench/charter.md`, README stages, SPEC skeleton | `workbench check` | answer its questions |
| Decide | `/workbench:scope` | draft questions in `workbench/decisions.yaml` | | keep, drop, reword |
| | `/workbench:research` | an explainer per question, options, a recommendation | challenger | choose |
| | `/workbench:record` | your choices applied everywhere (run it before research too, to apply keep and drop) | `workbench check` | |
| Plan | `/workbench:design` | `workbench/designs/<name>.md`: placement, reuse, deletions | reviewer | |
| | `/workbench:brief` | `workbench/briefs/<name>.md`: the page you approve | | approve, or comment |
| Build | `/workbench:build` | code, tests, `workbench/builds/<name>.md`, one part per session | tests | |
| | `/workbench:audit` | `workbench/audits/<name>.md` | auditor | pick the fixes |
| | `/workbench:build ... fix` | the fixes you picked | tests | |
| Close | `/workbench:spec` | SPEC.md as built, README items ticked | `workbench check` | |

`/workbench:revise` answers your comments on a brief or an audit. One file name is used for a piece of work across the four folders.

An explainer is either markdown (TeX, mermaid, tables and images work) or a self-contained HTML page in `workbench/notes/`. Cards link to it and Documents lists it.

## Where files go

Two sides that never mix. The project and what it produces stay where the project keeps them: SPEC.md, README.md, code, tests, data, its own `docs/` (a system map, a style guide) and `reports/`, the pages its code builds. Everything the workbench writes lives under one folder, `workbench/` by default (`board.root` in the decisions file; `workbench init --root <name>` picks another; `workbench root` prints it):

```
workbench/decisions.yaml   the decision cards
workbench/charter.md       purpose, users, non-goals
workbench/designs/ briefs/ builds/ audits/ reviews/   one file name per piece of work
workbench/notes/           explainers, markdown or self-contained HTML
.workbench/                the dashboard's runtime files (inbox, comments, sessions), gitignored
```

The rule for sessions: what the system produces goes in `reports/` (or the project's own output folder, `board.reports`); what only explains or documents goes in `workbench/notes/`. The skills write `<root>/` for the folder.

A project made before the root existed keeps working: with no `workbench/decisions.yaml` and a `docs/decisions.yaml`, the root is `docs`. `workbench migrate --dry-run` shows the move to the new layout and `workbench migrate` makes it (on a clean tree; `--to <name>` for another folder name): it `git mv`s decisions.yaml, charter.md, designs, briefs, builds, audits, reviews and notes from `docs/` to `workbench/`, sets `board.root`, and rewrites the exact old paths (`docs/briefs/...`, `/doc/docs/notes/...`) in the moved files, README.md, SPEC.md, CLAUDE.md and the board's comment threads. It commits nothing; anything else in `docs/` stays there as a project document.

## The dashboard

![Home: what waits on you, what is ready to start, the project's phases](dashboard-home.png)

Five pages, one top bar, a light theme by day and a dark one you switch on yourself. Every document opens inside the dashboard.

- **Home:** what needs you, each with the button that does it; what is ready to start; the explainers to read before you choose; the phases and stages of the project.
- **Decisions:** the cards from `workbench/decisions.yaml`, grouped, with tabs for open, proposed, decided and all. A card page has the decision, one tab per explainer (opened inline), the options, Claude's recommendation and the challenger's doubts. A bar at the bottom takes your choice and note; Send puts all marks in the inbox together. A decided card shows its trail: the audit findings on it, and where it was built and tested.
- **Work:** one row per piece of work with its pipeline (design, brief, build note, audit, spec) and the next step as buttons. The piece's page holds the build's open questions (Answer, Ask Claude), its parts with their checks, and its audits with a checkbox per finding; Save my picks writes your picks as a comment.
- **Documents:** explainers in reading order, designs, briefs, builds and audits per piece of work, reviews, and the project's own pages and map. Each names the cards or the work it belongs to.
- **Reader:** markdown with maths and mermaid, or a self-contained HTML page. A rail names what the document belongs to and the cards it explains; a brief or an audit also has a comment box.

![A card: the decision, its explainer in a tab, the options, and the bar where you choose](dashboard-card.png)

The pages of earlier versions (`/cards`, `/library`, `/map`, `/audits`, `/doc/<file>.md`) redirect into the new ones, so old links still work. The front end is plain JavaScript in `board/web/`; `board/api.py` shapes what the page reads (`/api/state`, `/api/doc`), and `board.py` does the reading and the writes.

Build sessions keep a build note, which the dashboard reads. In sessions the dashboard launches, a hook (passed with `--settings` per launch; there is no plugin-wide hook) keeps a pulse file (the last step, the last thing the session said and when, a step repeated while it waits on a run) and, only while a part is building, reminds the session to tick its note (at most twice unanswered).

Questions a session leaves for you go as numbered items under the Open line of the note's `## Next`. The dashboard shows each with an answer box; answers and your questions about an item go to `.workbench/answers/<note>`. `/workbench:revise questions` replies to your questions, and the next build session acts on your answers.

It listens on 127.0.0.1 only and writes only to `.workbench/` and a brief's `Approved:` line. `--port` changes the port; `--agent agy|claude` (or `WORKBENCH_AGENT`) chooses the agent CLI launched by buttons (`agy -i` / `agy --resume`, or `claude`); `--env NAME=value` passes a variable to launched sessions (`--env WORKBENCH_AUTO_CHAIN=1` opts into unattended part chaining in Claude mode; `--env WORKBENCH_CTX_LIMIT=400000` moves the context handoff point, default 200k tokens).

The same command serves sessions:

| Command | What it does |
|---|---|
| `workbench check` | the decision docs agree (cards, SPEC and README citations, ticked parts only on decided cards) |
| `workbench card --list`, `workbench card A1 A2` | cards one line each, or just the named cards with their line range, so no session reads `decisions.yaml` whole |
| `workbench note workbench/builds/<note> next\|part <k>` | one section (`## Next` or `## Part <k>`) of a build note with its line range |
| `workbench answers workbench/builds/<note>` | the user's latest answer to each open item of a build note |
| `workbench tidy` | drops week-old launch scripts and prompt files and stale relaunch flags in `.workbench/` (also run on every launch) |
| `workbench init [--root <name>]` | the `workbench/` folder with the decisions file and document folders, never overwriting |
| `workbench root` | the workbench folder of this project (`workbench`, or `docs` in an old project) |
| `workbench migrate [--dry-run] [--to <name>]` | moves an old project's workbench files from `docs/` to `workbench/` (see Where files go) |

## Large work: parts

A brief too large for one session is cut into `## Part k` sections. Each build session builds the next part, ticks its statements in the build note as their tests pass, and rewrites the note's `## Next`. By default, the human stays in the loop at every part boundary. In Claude Code dashboard-launched sessions, unattended auto-chaining is opt-in via `WORKBENCH_AUTO_CHAIN=1` (e.g. `workbench --agent claude --env WORKBENCH_AUTO_CHAIN=1`): when enabled, sessions hand off by themselves on Linux, macOS and WSL (it finds the claude process with `ps`) when context passes 200k tokens (`WORKBENCH_CTX_LIMIT`), after finishing an earlier part's leftovers, or after a finished part when no audit is due. A question for the user under Open, or the user typing in the session, stops the chain (at most 12 sessions per launch). A write that cuts sections out of the build note, shrinks it over 40%, or removes an already-ticked `- [x]` statement is undone by the hook. A statement you defer is marked `[~]` with its deferred-work id and counts as closed. The brief's `Audits after parts: 2, 4` line says where audits fall; the last part is always audited. A part that waits on an undecided card shows as waiting, and `workbench check` fails if it is built anyway.

## Models

| Opus: judgment that is costly to get wrong | Sonnet: work against something decided |
|---|---|
| frame, research, design, the auditor | setup, scope, record, brief, build, audit, revise, spec, the challenger, the reviewer |

The model is the `model:` line in each skill and agent; in Claude Code mode the dashboard passes it with `--model` (skipped in `agy` mode).

## Layout

```
.claude-plugin/   plugin.json, marketplace.json
skills/           one folder per step; setup holds the CLAUDE.md template
agents/           challenger, reviewer, auditor (no edit tools; the auditor has Bash, so it is told, not stopped, to write nothing)
board/            board.py (server, init, check, migrate; run by uv), api.py (JSON for the page), web/ (the page), build_pulse.py (the hook)
evals/            fixed scenarios for the rules that matter most
TODO.md           plugin work not done yet
bin/workbench     the dashboard command
docs/             overview.html (the picture), loop.svg and the screenshots used by this reference
```

## Project checks

A project's own rules (rebuild a generated page and fail on drift, a test after editing the README, a stored-table check) go in the decisions file as a list of shell commands:

```yaml
board:
  checks: [uv run python scripts/build_map.py --check, uv run pytest tests/test_v2_list.py]
```

`workbench check` runs each from the project root and fails, printing the last lines of output, on any non-zero exit. Every skill already runs `workbench check` until it passes, so the rules run at record, build, spec and audit with no extra text. Keep each command fast (the limit is 30 minutes) and make it say what is wrong.

## Requirements

git, `uv`, `python3` and `agy` or `claude` on PATH; `workbench` linked into PATH (see Quick start); a terminal the dashboard can open (wt.exe, macOS Terminal or x-terminal-emulator). Stage items are `- [ ]` lines under `### <stage>` in README.md; deferred work is a list under `## Later` (or `board.later`) whose items start with an id such as `V2.7`, and `workbench check` fails on a `deferred <id>` that is not on it. Commands find the project root from any subdirectory (the nearest folder with a decisions file or .git).

## Tests

`uv run --with pytest --with pyyaml pytest tests` runs the CLI truth tests. `claude plugin eval` (see evals/README.md) checks the skills.

## Updating

The plugin loads from a cached copy keyed on the version in `.claude-plugin/plugin.json`, not live from this directory: after any change, bump the version, then run `claude plugin marketplace update workbench` and `claude plugin update workbench@workbench`, and start a new session. The `workbench` command on PATH is a symlink into this directory and is always current, so a stale cache gives new commands with old skills. MIT licensed.