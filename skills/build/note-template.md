# <Brief title>: build

Brief: [docs/briefs/<file>](/doc/docs/briefs/<file>). Design: [docs/designs/<file>](/doc/docs/designs/<file>). Branch `<branch>`.

## Part 1: <title as in the brief>

Status: not started | building | done | blocked: <why, and what unblocks it>

- [ ] <statement, as in the brief> -> <what was built> -> `tests/<file>::<test>`

## Next

Next part: 2 of <n>

The handoff to the next session, rewritten (never appended to) at the end of each one; at most five lines, no recap of
what is done (the ticks say that). The `Next part` line is left out once the last part is built.

- Start: <the first file or function to write, from the design>
- Reuse: <what this part built that the next one calls: names, not explanations>
- Watch: <a trap found on contact with the code, or "nothing">
- Open: <each loose end as done, a deferred-work id, or a blocker for the user; nothing stays here two sessions running>

## Fixes after part <k>

Audit findings the user agreed to (the fix session): finding -> what changed -> test. One section per audit.

## Record

- Deviations from the design, and why.
- What I decided myself.
- Tests added and removed.
