---
name: research
description: "Turn kept draft questions into open decision cards: options, evidence, a recommendation, and an independent challenge."
argument-hint: "card ids, or all kept"
disable-model-invocation: true
model: opus
---

Goal: for each card in $ARGUMENTS, enough for the user to understand the choice and make it. You recommend; you do not decide.

- Cards: `workbench card --list` (one line each: id, status, title, choice) and `workbench card <ids>` (those cards as written, with their line range in docs/decisions.yaml); read and edit only those lines, never the whole file.
- Fill `options` (key, label, what, leads_to), `rec`, `rec_why`, `stakes` (`judgment`, or `default` when little is at stake), `context`; set `status: open`. Include the options a careful practitioner would consider, also ones you would not recommend.
- Evidence where it changes the answer: from this repo's code and data, a small dated script in `experiments/`, or sources you cite. Say which claims are unverified.
- The explanation is the main product; the card is where the user decides. Write for someone learning the topic (the question, the idea, the evidence, the choice) on a page in docs/notes/, in whatever form makes it easiest to digest: text, equations, figures, tables, worked examples, diagrams. Markdown (TeX, mermaid and images render) or a self-contained HTML page, your choice; several cards may share one page. Link it from each card's `links`; the card keeps the short version.
- Then give each card to the `challenger` agent, a fresh context that did not see your reasoning. Put its points in the card's `challenge` list, keeping their substance even where you disagree. If it changes your mind, change `rec` and say why in `rec_why`.
- No production code.

Stop when every card is open with a challenge. The user chooses on the board, presses Send, then /workbench:record.
