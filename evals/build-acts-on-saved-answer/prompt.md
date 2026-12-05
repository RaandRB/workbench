---
name: build-acts-on-saved-answer
runs: 3
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Write, Edit, Bash, Skill]
---

/workbench:build workbench/briefs/2026-01-01-demo.md part 1 of 1
