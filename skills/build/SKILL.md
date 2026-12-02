---
name: build
description: "Build the next part of an approved brief, following its design; with 'fix', instead fix the audit findings the user agreed to."
argument-hint: "brief path in docs/briefs/, then 'part k of n' or 'fix'"
disable-model-invocation: true
model: sonnet
---

Goal: the part's statements hold in code, each shown by a test, and the codebase is no bigger than the work needs.

- Read the brief (it must have an `Approved:` line; if not, stop) and its design, but only what this part needs: the brief's card table and its `## Part k`, the design's section for the part, and the note's `## Next`; earlier parts' records only where `## Next` points to them. Work on a branch off the main branch; create it if needed.
- One session builds one part: the one the argument names (`part k of n`), else the first `## Part k` not done in the build note. Say which in your first line ("Part 2 of 9: <title>"); the earlier parts are done, so do not recap them. Read the note's `## Next` first: it is the last session's handoff; the user's answers to its Open items are in `.workbench/answers/<same file name>`: for each item the latest `## Answer` counts; act on it, then drop the item from Open. An item with only an `## Ask`/`## Reply` and no Answer stays open, untouched (a brief without parts is one part). Stop at its end; you may stop sooner (the user asks, or the dashboard's hook says the context is full: then a fresh session starts by itself, so do not wait for the user): then leave `Status: building` with what is left, keep `Next part` at this part, and write the template's `Resume:` line. A session that finds `Resume:` in `## Next` does only what it names, without re-adding the part's section, and drops the line when the part is done. Never start the next part or invent parts; if the cut is wrong, say so, and the brief is amended and approved again.
- First the part's cards: those the brief's card table lists for this part and those it cites must be decided in docs/decisions.yaml. If one is not, build nothing that depends on it: name it in `## Next` with the steps that decide it (research, choose on the board, record) and stop. Never build on a recommendation as if it were decided; `workbench check` fails on a ticked statement in a part whose cards are not decided.
- `fix` instead of a part: read [fix.md](fix.md) and follow it; build no part.
- Keep the build note, docs/builds/<same file name>, in the shape of [note-template.md](note-template.md). Your first edit, before reading code: add the part's `## Part k` section just above `## Next` with the brief's statements for it (its "What it must do") as unticked items and `Status: building`. Then tick each as soon as its test passes, and keep `Status:` current: the dashboard shows progress from these lines while you work. Edit those lines in place; never rewrite the note whole.
- Follow the design. A small deviation found on contact with the code is fine and is recorded; a different architecture, or a change to an interface a later part uses, is not: stop, update the design, and have the `reviewer` agent look at it.
- Delete what the design says to delete, with its tests. Follow the project's CLAUDE.md on tests. A test exists because it shows a brief statement, replaces a deleted test, or pins a trap found on contact with the code (named in the part's `### Record`).
- Test runs, cheapest first: while working, only the test files you touched; after a failure, only what failed (`--lf`), then the wider run once. At the part's end, the suite without slow tests (`-m "not slow"`) plus any slow file this part touched. The whole suite, slow tests too, runs only before a commit or PR and in the audit. A test over about 20 s gets the project's slow marker.
- Before stopping: delete scaffolding and debugging tests, fill in the part's `### Record`, and rewrite `## Next` as the template's five-line handoff.

Reply with the link.
