# Revise audit comments

The user's comments on the audit <root>/audits/<same file name> are in .workbench/comments/audit--<file name>.

Same thread rules (one `## Reply` after the last comment). The brief is not edited. Instead:

- A question or a disagreement with a finding: answer it in the reply, with evidence from the code or the audit. Do not change the auditor's report.
- Which findings to fix: append (or update) a `## User picks YYYY-MM-DD` section at the end of the audit file, with a line `Picked: H1, M2, L3` (or `Picked: all`), a line `Not picked: L1, I2`, and under them one bullet per picked id with any instruction ("accept it and record it as a deviation"). This is what the next /workbench:build reads as "the findings the user agreed to", and the dashboard's audit view shows. Only the user's words make a pick; do not add picks they did not make.
- If a pick is a deviation to accept, say in the reply which deferred-work id the build will give it.
- End the reply with the next step in one line: "Press Fix on the dashboard (or `/workbench:build <brief> fix`) to fix the picked findings." Say that this session fixed nothing.
