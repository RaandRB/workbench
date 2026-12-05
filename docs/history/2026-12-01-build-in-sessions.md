# Building one brief over several sessions

Adopted 2026-12-01 with the five rules from the review below, in RandR's and the workbench plugin's build, brief and audit skills.

## Why

Stage 2 is one design and one brief, but too large for one build session: the context fills, and a late part is
built by a session that has compacted away the early ones. The design already cuts the work into parts with
dependencies, and the build note already lives in a file. What is missing is a rule to stop at a part boundary and a
handoff the next session can start from cold.

## What changes

**`.claude/skills/build/SKILL.md`**, two additions:

1. *One part per session.* "If the design is split into parts, build the next part not yet done (or the session group
   the brief names) and stop at its boundary. Do not start the next part."
2. *Handoff.* "Before stopping, update the build note: tick the statements done, each with its test; add deviations;
   and end with `## Next`: the part to build next, where to start, and anything open (failing check, decision taken,
   data to regenerate). A new `/build` on the same brief reads the brief, its design part and `## Next`, and continues."

**`.claude/skills/brief/SKILL.md`**, one addition to "order of work":

3. "When the design has parts, the order of work names the build sessions (which parts each covers, and why it
   breaks there)."

**Unchanged:** one brief, one approval, one build note, one audit at the end (optionally a light audit after the
sessions that everything rests on), `/spec` once. No commits between sessions unless asked; all sessions on the
stage branch.

## How the Stage 2 sessions would fall

| Session | Parts | Break because |
|---|---|---|
| 1 | 1 conventions, curves | ends in a data regeneration |
| 2 | 2 market, daily batch | ends in the derived tables and a page recompute |
| 3 | 3 book and simple pricers, 5 scenarios | small and independent |
| 4 | 4 local vol, SLV, Bergomi | heaviest numerics |
| 5 | 6 revaluation, 7 risk | 7 reads only what 6 wrote |
| 6 | 8 backtest | long batch run |
| 7 | 9 page and exposition | mostly writing |


## Review: does it pile up?

Yes, this is worth adding: a 7-session build without a handoff rule degrades exactly as the Why says. The proposal
itself adds no new files or steps, which is the right shape. It has four places where work can grow without bound;
each needs one sentence.

**1. `## Next` becomes a backlog.** "Anything open" carried from session to session accumulates like a TODO list.
Rule: *`## Next` is rewritten each session, never appended. Every open item ends the session as one of three things:
done, on README's V2 list with an id, or a blocker that stops the build and is said to the user.* Nothing carries over
silently twice.

**2. Parts split into sub-parts.** A session that finds its part too big will invent part 3a, 3b, and the plan
becomes nested. Rule: *the parts are the brief's; a session may stop mid-part (`## Next` names the statement to
resume at) but does not create new parts. If the split is wrong, say so; the brief is amended and re-approved.*

**3. Tests per session.** Each session adds the tests for its part, then the next session adds tests around the
interfaces it consumes, which duplicate the first. Rule, already half there: *a test exists because it shows a brief
statement or replaces a deleted test; the build note's statement -> test map is the list. Scaffolding and debugging
tests made during a session are deleted before it stops.* The auditor already flags duplicates; the map makes it
checkable per session, not only at the end.

**4. Deviations compound.** Session 2 deviates from the design; sessions 3 to 7 build on the deviation, and the
design no longer describes the code. Rule: *a deviation that changes an interface a later part uses is not small:
stop, update the design (the reviewer looks at that change), then continue.*

**5. "Optionally a light audit" invites audit rounds.** Decide it up front, not per session: *the brief names any
checkpoint audit (here, after session 2: everything rests on conventions, curves and the market); its findings are
fixed before session 3; the final audit then covers only what came after.* No other audits. This also keeps the final
audit a size an auditor can read.

**Small dashboard support (optional).** The Build row could read the build note and say "Continue: session 3 of 7"
from `## Next`, so the button state comes from the file, not from memory.

With those five sentences (about ten lines across build and brief skills), I would add it, to RandR and to the
workbench plugin.
