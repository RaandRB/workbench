# Revise audit comments

The user's comments on the audit docs/audits/<same file name> are in .workbench/comments/audit--<file name>.

Same thread rules (one `## Reply` after the last comment). The brief is not edited. Instead:

- A question or a disagreement with a finding: answer it in the reply, with evidence from the code or the audit. Do not change the auditor's report.
- Which findings to fix: append (or update) a `## User picks YYYY-MM-DD` section at the end of the audit file, listing each picked finding id with any instruction ("accept it and record it as a deviation"), and the ids skipped. This is what the next /workbench:build reads as "the findings the user agreed to". Only the user's words make a pick; do not add picks they did not make.
- If a pick is a deviation to accept, say in the reply which deferred-work id the build will give it.
