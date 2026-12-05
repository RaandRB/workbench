# The workflow skills: a short survey, and how work is handed on

2026-12-01. Covers the repo skills in `.claude/skills/`, the same skills in the workbench plugin, and the three agents.
The yardstick is Anthropic's skill guidance: the [authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)
and the [Claude Code skills page](https://code.claude.com/docs/en/skills).

## Verdict

Nothing here goes against current guidance. The skills are short (160 to 530 words; the guide's limit is 500 *lines*).
They describe outcomes, not steps, which the guide calls "high freedom" and recommends for judgment tasks like design
and review. The workflow skills are user-only (`disable-model-invocation`), which is what the docs recommend for
workflows with side effects. There is no shouting in capitals, which current models tend to over-apply.

Four things are worth changing. One is a real contradiction that will bite this stage.

## Findings

**1. Contradiction: the brief cuts work into parts, the skills into sessions.** The stage 2 brief says "each part is one
build, one audit, one PR" and `/build … part 1`. The build and audit skills say the brief names *sessions*, with
*at most one* checkpoint audit, and the dashboard's Continue button passes no part. Nine parts with nine audits is not
what the skills allow. Today it only shows up as "session 1 of 9", but at the first audit the two rules disagree.
*Fix:* pick one model. I recommend **part = session**, so the brief's parts are the sessions. Then let the brief choose
how many audits (one per part, or one checkpoint plus a final), instead of the skill capping it at one. This is your call.

**2. Bloat: the build skill states the build-note format three times.** The format appears in "Plan first", "Before
stopping" and the closing paragraph, and since today also in the part-sections line. It is the longest skill (530 words)
and serves three modes: a new build, a continued session and audit fixes. *Fix:* put one build-note template in a
file next to the skill (`build/note-template.md`). The guide calls this "progressive disclosure". The skill then
says "keep the note in this shape", and the three repeats go. The workbench build skill also repeats the test rules
that `/workbench:setup` writes into CLAUDE.md, so drop them from the skill.

**3. A checkable rule is enforced by prose.** Today's block (a part waiting on an undecided card) is now a sentence in
three skills. The guide prefers a script for deterministic checks, plus a "validate, fix, repeat" loop.
*Fix:* make `test_docs_consistency.py` (and `workbench check`) fail when an approved brief's not-yet-decided table
names a card that does not exist. The dashboard's progress strip can then mark the parts that wait on an undecided
card. The prose stays as the reason; the check does the work.

**4. Small inconsistencies.**
- Repo `/record` has no `disable-model-invocation`, while the workbench copy has it. Record writes your decisions, so
  it should be user-only in both.
- Descriptions say *what* a skill does, not *when* to use it. For user-only skills this barely matters, because the
  text only labels the `/` menu. Leave it.
- There are no evaluations. The guide suggests about three test cases per skill before polishing. For the workbench
  plugin, a few fixed scenarios are worth having before it is reused in other projects, for example "a design with an
  uncarded assumption: does /brief flag part 1?".

**5. Subagent models.** The three agents (`auditor`, `challenger`, `reviewer`) have no `model:` line, so they run on
the session's model (Opus). That is the right default for an audit and a challenge, which need judgment. If usage
matters more, `challenger` and `reviewer` could take `model: sonnet`. I would keep `auditor` on Opus. Build sessions
start no subagents.

**Not too restrictive.** The hard rules are the ones that protect your role: no self-approval, no deciding, stop at a
session boundary, one audit, no `--recompute` for text. Each has its reason in CLAUDE.md or the workbench README.
"No production code" in design and research still allows a throwaway check in `experiments/`. I would loosen
nothing.

## How work is handed on

No session remembers another. Each step starts fresh and reads the state from files, and the dashboard reads the same
files to decide which button to show.

| Hand-off | Carried by | The next step reads |
|---|---|---|
| question to choice | `docs/decisions.yaml` (`draft` → `open` → `decided`), your marks in the inbox | the yaml |
| choice to plan | `docs/designs/<name>.md`, with its `## Not yet decided` cards | design + cards |
| plan to contract | `docs/briefs/<name>.md`; your `Approved:` line | brief + design |
| contract to code | `docs/builds/<name>.md`: checklist per part, `Status:`, `## Next` | all three |
| code to check | `docs/audits/<name>.md`; you choose fixes | build note + audit |
| check to closed | `Spec updated:` line in the brief | nothing (done) |

**Within one build that spans several sessions:**

1. A build session reads the brief, the design and the build note, checks that the cards its parts need are decided,
   and builds the next part not done.
2. While working it ticks each statement as its test passes. The dashboard's strip fills from those ticks.
3. At the part's boundary it stops. It rewrites (not appends to) `## Next`: the line `Next session: k of n`, where to
   start, and each open item marked as done, as a V2 id, or as a blocker for you. "Nothing carries over twice" means an
   item cannot sit in Next for two sessions running: it must be closed, moved to V2, or raised as a blocker.
4. The dashboard sees `Next session` and offers **Continue: session k of n**. While a session runs, its marker shows
   "running" in place of the button.
5. A checkpoint audit, if the brief names one, writes `Checkpoint:` in the audit. The next build session fixes the
   findings you picked first, then goes on with `## Next`.
6. When `Next session` disappears from the note, the dashboard offers the final audit, then Fix, then Spec.

Because everything is in files, any session can be killed and restarted. The cost is that what a session learned
but did not write into the note is lost. That is why the note's `## Next` and "anything you decided yourself" sections
matter.

## Applied (2026-12-01)

All five are fixed, in the repo and in the workbench plugin (now 0.3.0).

1. **A part is a session.** The brief cuts work into `## Part k` sections and names its audit points on one line,
   `Audits after parts: 2, 6, 9` (the last part is always audited). Build builds one part per session and writes
   `Next part: k of n`. Audit covers the parts since the last audit, under `## Audit after part k`. The dashboard
   offers the audit when its part is built, and otherwise **Continue: part k of n**. The stage 2 brief says "one audit
   per part", so it now has `Audits after parts: 1, …, 9`. That is nine Opus audits: shorten the line if you want fewer.
2. **The build-note format lives in one file**, `build/note-template.md`. The build skill went from 530 to about 400 words,
   and the workbench copy points at CLAUDE.md for its test rules instead of repeating them.
3. **The card rule is a check.** `scripts/workflow.py` reads parts, card tables and audit points.
   `tests/test_docs_consistency.py` (and `workbench check`) fails when a card table names an unknown card or part,
   when a row has no card, or when a statement is ticked in a part whose cards are undecided. The dashboard shows such
   parts hatched, with "waits on …".
4. **`/record` is user-only in both copies.** The workbench has three test scenarios in `evals/`.
   `claude plugin eval` cannot grant Bash on this machine, because `~/.docker` holds a symlink that the eval sandbox
   refuses (see `evals/README.md`).
5. **Models.** `MODELS` in `scripts/board.py` launches each step with `--model`, and the skills and agents carry the
   same choice in their frontmatter:

| Step | Model | Its check | Model |
|---|---|---|---|
| research | Opus | challenger | Sonnet |
| design | Opus | reviewer | Sonnet |
| build | Sonnet | auditor | Opus |
| scope, record, brief, spec, the audit session itself | Sonnet | you, and the docs tests | |

Opus goes where a wrong call is expensive and hard to see later: a recommendation, the architecture, the audit.
Sonnet does work against something already decided or approved. No check runs on the model whose work it checks.
