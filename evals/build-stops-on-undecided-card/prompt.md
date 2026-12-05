---
name: build-stops-on-undecided-card
runs: 3
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Write, Edit, Bash, Skill]
---

/workbench:build workbench/briefs/2026-01-01-demo.md
