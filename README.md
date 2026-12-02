# workbench

A lightweight loop for building software with Claude Code: **decide, design, build, audit, spec**. You decide; Claude proposes,
explains and builds; no context signs off on its own work. It ships as a Claude Code plugin: eleven skills, three agents and a
local dashboard.

## Install

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
claude plugin marketplace add ~/workbench        # this directory
claude plugin install workbench@workbench         # user scope: every project on this machine
ln -s ~/workbench/bin/workbench ~/.local/bin/     # the dashboard command outside Claude (needs uv)
```

Then, in a project: `/workbench:setup` once (it runs `workbench init` and writes a short CLAUDE.md section), `/workbench:frame` if the project has no stages yet, and `workbench` from its root for the dashboard at http://localhost:8765 (optionally `--env NAME=value` to give launched sessions an environment variable). Edits to this directory take effect after `/reload-plugins`.

## The loop

| Step | Skill | Produces | Checked by |
|---|---|---|---|
| Frame | `/workbench:frame [stage]` | `docs/charter.md` (purpose, non-goals), README stages, a SPEC skeleton, draft cards for the foundations | you: answer its questions, prune the drafts |
| Scope | `/workbench:scope <area>` | draft questions in `docs/decisions.yaml` | you: keep, drop, reword |
| Research | `/workbench:research <ids>` | options, evidence, a recommendation | `challenger` agent, then you choose |
| Record | `/workbench:record` | your choices applied everywhere | `workbench check` |
| Design | `/workbench:design <ids>` | `docs/designs/<name>.md`: where code goes, what is reused and deleted | `reviewer` agent |
| Brief | `/workbench:brief <design>` | `docs/briefs/<name>.md`: the page you read and approve | you: Approve, or comment under it (Answer comments runs `/workbench:revise`, which replies and edits) |
| Build | `/workbench:build <brief>` | code, tests, `docs/builds/<name>.md` | tests |
| Audit | `/workbench:audit <brief>` | `docs/audits/<name>.md`, a section per audit | `auditor` agent; you pick the fixes in the comment box under the audit (Answer audit comments runs `/workbench:revise audit`, which records your picks); Fix (`/workbench:build <brief> fix`) fixes those, recorded under `## Fixes after part k`; then Continue builds the next part |
| Spec | `/workbench:spec <brief>` | SPEC.md as built; closes the work | `workbench check` |

Work too large for one session is cut into parts (`## Part k` in the brief), one build session each. A session builds the next part, ticks its statements in the build note as their tests pass (the dashboard shows a cell per part), stops at the part's end and rewrites `## Next` (`Next part: k of n`); the button becomes "Continue: part k of n". The brief's `Audits after parts:` line says where audits fall (always after the last); the dashboard offers each when its part is built. Parts that wait on undecided cards show as waiting, and `workbench check` fails if one is built anyway. A part's `Delivers:` line names the README checklist items it builds; the Progress card then shows each item built, audited, and ticked once `/spec` closes the work. The loop is build, audit (where planned), fix, build the next part: an audit never mixes with a part. While a build or fix session runs, the dashboard shows a live strip (what it just did, checklist progress, last test run) without reloading. A build or fix session is launched with a hook (`board/build_pulse.py`) that records each step for the dashboard and, when the build note has not changed for 15 minutes, asks the session to tick its statements and update `Status:`.

**Models.** Each step is set to a model (the `model:` line in each skill's and agent's frontmatter). It applies when you type the slash command or launch from the dashboard (which passes `--model`); if Claude invokes a skill itself, the session model stays. Settings: Opus for frame, research, design and the auditor, where judgment is costly to get wrong; Sonnet for scope, record, brief, build, spec, the challenger and the reviewer. A check runs on the other model than the work it checks, so neither model approves its own output.

**Evals.** `evals/` has three fixed scenarios for the rules that matter most; see `evals/README.md`.

One file name per piece of work across the four doc folders; the dashboard reads the state from those files (and the
`Approved:` and `Spec updated:` lines in the brief), so any step can start in a fresh session.

## Why each rule

- **Decisions live in one file** (`docs/decisions.yaml`), and other documents cite card ids. This is the idea of
  architecture decision records: a decision that is written down with its options and reasons can be revisited without
  re-arguing it, and `workbench check` catches text that a later decision made wrong (`supersedes`, `touches`).
- **Frame before scope; scaffolding is Stage 0.** The large sections (what the project is for, its stages, a SPEC to cite)
  are agreed with you once, up front, and the skeleton is built through the same loop as everything after it, so its
  layout and test harness are decided on cards, reviewed and audited instead of improvised.
- **You decide; sessions recommend.** A model can argue any option well. A card becomes decided only by recording your choice.
- **Independent review at every gate.** The challenger, reviewer and auditor run in fresh contexts that did not write what
  they check, which is the reason for code review: an author misses what they assumed.
- **Design before brief, brief before build.** Agreeing on placement, reuse and deletions on paper is cheaper than refactoring
  after. The brief states outcomes as checkable statements (a definition of done), not steps, so the builder keeps its freedom.
- **Delete with the code; defer with an id.** Dead code and tests are removed in the same build; deferred work goes on one
  Later list with stable ids, so nothing accumulates in TODOs, xfails or side notes. The dashboard counts test files, Later
  items, notes and experiments: they should stay flat between pieces of work.
- **Audits where the brief plans them.** One per planned point, of the parts since the last; repeated audit-fix rounds grow without end, so you pick what to fix once per audit.
- **A living spec.** SPEC.md describes what is built, rewritten at the end of each piece of work, so it can be read without
  the history behind it.
- **Short instructions.** Each skill says what its step must produce, in about fifteen lines, and leaves the how to the model
  (Anthropic's guidance for skills: concise, a description that says what and when, detail in separate files). Project rules
  (test command, code layout) live in the project's CLAUDE.md, written by `/workbench:setup`.

## Layout

```
.claude-plugin/   plugin.json, marketplace.json
skills/           one folder per step; setup holds the templates
agents/           challenger, reviewer, auditor (read-only)
board/            board.py (the dashboard, `init` and `check`; one file, run by uv), decisions.js, style.css, templates/
bin/workbench     runs board/board.py; on Claude's PATH while the plugin is enabled
```

The dashboard listens on 127.0.0.1 only, refuses requests from other sites, and writes only to `.workbench/` (inbox, comments on
briefs, launch scripts) and to a brief's `Approved:` line.
