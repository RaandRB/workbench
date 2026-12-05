# Workflow: adding design, build and spec steps

A proposal for the steps between a decided card and a finished module. Nothing is changed yet; CLAUDE.md says the rules change only with your agreement.

## Today

scope → research (+ challenger) → record → brief → *Approve* → build → audit

Two gaps:

- **Build is not a step with a contract.** It is a one-paragraph prompt in `scripts/board.py` (`BUILD`). It says "build from the brief" but nothing about planning, where code goes, or what to remove.
- **Nothing closes the loop.** After the audit, SPEC still describes what was *planned*, the README checklist is ticked by hand if at all, and nobody looks at whether the new code duplicated or orphaned old code.

## Proposed

| # | Step | Produces | Checked by | You |
|---|------|----------|------------|-----|
| 1 | scope | draft cards | — | keep / drop / reword, Send |
| 2 | research | open cards | `challenger` | choose, Send |
| 3 | record | decided cards, SPEC cites them | docs test | — |
| 4 | **design** (new) | the software plan for the stage | new `reviewer` agent | — (you read it inside the brief) |
| 5 | brief | one explained page: what, why, how it fits | — | read, **Approve** |
| 6 | **build** (now a skill) | code + tests + build note | tests | — |
| 7 | audit | findings vs. brief *and* design | `auditor` | say what to fix |
| 8 | **spec** (new) | SPEC and README describe what was built | docs test | read the diff |

Only one new approval gate for you (the brief, as now). The new steps add work for sessions, not for you.

## Step 4: design, and why before the brief rather than after

You suggested a software-planning step. I agree it is worth having, and I would put it **before** the brief, not between brief and build.

The reason: the brief is the thing you approve and the auditor checks against. If the plan of modules and interfaces is made after approval, the most consequential choices (what goes where, what is reused, what is replaced) are made by the builder with nobody reviewing them, which is exactly how refactors and leftovers happen. If it is made before, it becomes part of what you approve and what the audit checks.

What the design step does (reads the code, writes no production code):

- **Placement.** Each new function or class: which package (A1), which file, its public signature and the data it takes and returns. Import direction stays conventions → curves → forwards/surfaces → market → pricing.
- **Reuse.** What already exists that the stage should call instead of rewrite (e.g. `curves/bootstrap.py`, `surfaces/grid.py`), and any existing function the new code will change.
- **Removal.** What becomes dead or duplicate when this lands, and is deleted in the same build. This is the main defence against garbage: deletion is planned, not left to goodwill.
- **Seams for later.** Which V2 items (by id) the interfaces must not block, and nothing more: no speculative generality.
- **Tests.** The truth test per function (known input → known answer) and where it lives.

Then a fresh-context `reviewer` agent (same principle as challenger and auditor: no one signs off on their own work) reads the design against the code and argues against it: duplication it missed, wrong package, an interface that will force a refactor at the next stage, over-engineering. Its points go into the design, as the challenger's do on cards.

## Step 5: the brief as a page you can read

The brief already renders as HTML at `/doc/...`. What is missing is the writing, not the format, so I would keep markdown as the source (the Approve button, the auditor and the dashboard all parse it) and change what the brief must contain:

1. **What this stage delivers**, in plain words, and which cards it implements.
2. **Per card**: the decision, the idea behind it (lecturer register: question, idea, math, evidence, choice), and the checkable statements (known input → known answer, tolerances).
3. **How it fits**: the design from step 4, with a small module diagram, what is reused, what is deleted.
4. **What it deliberately does not do**, with V2 ids.
5. **Order of work and risks.**

If you would rather have a hand-built standalone HTML file per brief, that is possible, but it costs: the Approve button, auditor and dashboard would need to read HTML, and edits get harder. I recommend improving the `/doc` renderer for briefs instead (table of contents, card chips linking to the board, figures inline).

## Step 6: build as a skill

`/build <brief>` replaces the `BUILD` prompt:

- Start by writing the plan: the brief's statements as an ordered checklist in the build note, following the design. If the design turns out wrong on contact with the code, **stop and say so** in the note rather than improvising a different architecture; a small deviation is allowed but recorded.
- Build on the stage branch, one focused test per new function, only those tests while working, full suite once at the end (as now).
- Delete what the design said to delete.
- Build note: each brief statement → what was built → the test that shows it; deviations from the design; anything decided by the builder.

## Step 7: audit, slightly wider

The auditor also checks the build against the design: files and packages as planned, planned deletions done, no new module that duplicates an existing one, no import against the direction.

## Step 8: spec

After the audit fixes, `/spec <brief>` rewrites the touched SPEC sections from "decided" to "as built": the model, its parameters, its interfaces, the tests that pin it, and links to the explainer page. It ticks the README checklist items the build delivered. `tests/test_docs_consistency.py` must pass. This is the step that makes SPEC the final description of each module rather than a history of plans.

## Guards that hold without anyone remembering

Steps help, but the cheapest defence against an architecture drifting is a test:

- **Import direction test**: a test that parses `src/randr/**` imports and fails on any import against A1's order. Takes milliseconds.
- **No orphans**: a check that every module in `src/randr` is imported by a test or another module, and that `experiments/` files are cited from a card or note.

## What would change

- New: `.claude/skills/design`, `.claude/skills/build`, `.claude/skills/spec`, `.claude/agents/reviewer.md`, `docs/designs/`, an import-direction test.
- Edited: `brief` and `audit` skills, the auditor agent, `scripts/board.py` (prompts), `scripts/dashboard.py` (buttons and "what waits on you" for the new states), CLAUDE.md's "usual loop".

## Questions for you

1. Design before the brief (my recommendation), or between brief and build as you first suggested?
2. Brief: markdown source rendered better (recommended), or a standalone HTML file?
3. Should the spec step's SPEC diff wait for your OK, or is the docs test plus the audit enough?
