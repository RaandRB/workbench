# <Brief title>: build

Brief: [<root>/briefs/<file>](/doc/<root>/briefs/<file>). Design: [<root>/designs/<file>](/doc/<root>/designs/<file>). Branch `<branch>`.

Sections in the order they happen (each part, then `## Fixes after part k` when an audit's fixes are made); `## Next` is always last.

## Part 1: <title as in the brief>

Status: not started | building | done | blocked: <why, and what unblocks it>

- [ ] <statement, as in the brief> -> <what was built> -> `tests/<file>::<test>`
- [~] <a statement the user deferred> -> deferred <deferred-work id> -> <why> (counts as closed)

### Record

- Deviations from the design, and why.
- What I decided myself.
- Tests added and removed.

Each Record line is short: what happened and its number, in one or two sentences. Long evidence (tables, tried and
dropped options, rebuild timings, check logs) goes in the study or page it came from (experiments/, <root>/notes/), and the
line links it. The note is read part by part, and the dashboard folds the parts that are done.

## Fixes after part <k>

Status: fixing | done (<date>)

- [ ] M2 -> <what changed> -> `tests/<file>::<test>`
- [ ] M6 -> deferred <deferred-work id> -> <why>

One line per picked finding, id first (see fix.md): the change and its test, not the investigation; that goes in a linked study as above. One section per audit.

## Next

Next part: 2 of <n>

The handoff to the next session, rewritten (never appended to) at the end of each one; the Next part line plus at most five bullets, no recap of
what is done (the ticks say that). The `Next part` line is left out once the last part is built.

A session that stops before its part's end keeps `Status: building` and `Next part` at the same part, and writes
`Resume` in place of `Start`; the session that finishes the part drops it.

- Resume: <only when the part is unfinished: what is left of part k, the first step first, and any run in flight or stored>
- Start: <the first file or function to write, from the design>
- Reuse: <what this part built that the next one calls: names, not explanations>
- Watch: <a trap found on contact with the code, or "nothing">
- Open: <each loose end as done, a deferred-work id, or a blocker for the user; nothing stays here two sessions running, except a question waiting for the user>
  1. <a question for the user, on one line: the question first, then 2 or 3 sentences a reader can answer from without the note>
     <optional detail, indented under it: numbers, options, your recommendation; "- " lines are bullets>

Questions for the user go as numbered items under the Open line (they may make ## Next longer than five lines). The
dashboard shows each with its detail folded and an answer box; the user's answers, questions and the replies are in .workbench/answers/<same file name>. Never reword an item's first line while it is open: answers are keyed on it.
