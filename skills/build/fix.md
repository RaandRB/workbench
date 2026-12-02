# Fix session

Read the latest `## Audit after part k` in docs/audits/<same file name> and its `## User picks` (no picks: say so and stop; ask if a pick is unclear). Fix each picked finding with its test, and record it in the note under `## Fixes after part k` (a new section just above `## Next`; that exact heading, the dashboard reads it): a `Status:` line, then one line per picked finding, its id first, unticked when you start and ticked when done:
- ``- [x] M2 -> <what changed> -> `tests/<file>::<test>` `` (a fix; "no new test: <why>" in place of the test if none can show it);
- `- [x] M6 -> deferred <deferred-work id> -> <why>` (accepted as a deviation: the id is on the README's deferred-work list).
Details go in indented bullets under the line. One finding per line, so the dashboard can show each finding's change and test. Update `## Next` only if a fix changes what the next part starts from. Then stop.
