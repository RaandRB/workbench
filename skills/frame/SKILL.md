---
name: frame
description: "Frame the project before any area is scoped: purpose and non-goals, the stages as README checklists, a SPEC skeleton, and draft cards for the foundations. Run once after setup, and again to add or re-cut a stage."
argument-hint: "empty for the whole project, or the stage to add or re-cut"
model: opus
---

First run `workbench root` and use its output wherever `<root>` appears below (`workbench` in a new project, `docs` in an older one); do not assume the name. When you call an agent, tell it the root.

Goal: the large sections exist before /workbench:scope needs them. The user can see what the project is for, how it is cut into stages, and which foundational choices come first.

- Read what is there: README.md, SPEC.md, AGENTS.md (or CLAUDE.md), <root>/charter.md, decided cards, the code. With $ARGUMENTS, frame only that stage. Ticked items and stages with work in flight stay as they are; to change those, ask the user.
- Ask before writing, a few questions at a time (ask the user, using the interactive question tool where the options are clear): what it is for and who uses it, what done looks like, what it must not do, constraints (language, data, hardware, time), what already exists. Stop when the stages can be cut, and say what you assumed.
- <root>/charter.md: purpose, users, what done looks like, non-goals, constraints. One page in plain words. Later steps check scope against it: cite it, do not repeat it.
- README.md: one `### Stage k: <name>` section per stage, with `- [ ]` items that are checkable outcomes, and the deferred-work list (`board.later` in <root>/decisions.yaml). A project without code starts with Stage 0, the skeleton: package layout and import order, the test harness with one passing test, and `workbench check` passing. Each stage is one brief, cut into parts. If a stage needs more than about ten parts, split it into two stages.
- SPEC.md: one `##` section per area the stages build, each saying `Planned (Stage k).` and what it will hold, so cards and briefs have something to cite. Never describe planned work as built.
- <root>/decisions.yaml: the foundational questions the first stage needs (stack, layout and import order, test framework, data sources, anything the later stages all depend on), written as `status: draft` cards the way /workbench:scope writes them. Each card's `why` names the stages it blocks. A few blocking questions beat many that do not; in your reply, name what you left to defaults.
- Run `workbench check` until it passes.

Reply with one line per stage, the draft card ids, and the link `/doc/<root>/charter.md`. The user prunes the drafts on the board. After research and record, Stage 0 goes through design, brief and build like any other stage.
