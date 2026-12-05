# Fix session

Read the latest `## Audit after part k` in <root>/audits/<same file name>. First settle the picks, so the user never needs a separate step:
- An unanswered comment in .workbench/comments/audit--<file name> (a `## Comment` after the last `## Reply`) is the user's pick or question: do what [../revise/audit.md](../revise/audit.md) says (record `## User picks`, append the reply), then carry on below. A comment that only asks a question or disputes a finding picks nothing: answer it and stop.
- No open comment and no `## User picks` for this audit: say so and stop. Ask if a pick is unclear.

Then read the `## User picks`. Fix each picked finding with its test, and record it in the note under `## Fixes after part k` (a new section just above `## Next`; that exact heading, the dashboard reads it): a `Status:` line, then one line per picked finding, its id first, unticked when you start and ticked when done:
- ``- [x] M2 -> <what changed> -> `tests/<file>::<test>` `` (a fix; "no new test: <why>" in place of the test if none can show it);
- `- [x] M6 -> deferred <deferred-work id> -> <why>` (accepted as a deviation: the id is on the README's deferred-work list).
Details go in indented bullets under the line. One finding per line, so the dashboard can show each finding's change and test. Tests: each finding's own tests while you fix it, then the suite without slow tests once at the end (plus any slow file a fix touched); not the whole suite. Update `## Next` only if a fix changes what the next part starts from. Then stop.
