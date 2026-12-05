# workbench

A plugin for Antigravity (`agy`) and Claude Code for building software in a loop where you make the decisions and the agent proposes, builds and is checked by a fresh context. Eleven skills, three read-only reviewer agents and a local dashboard; all state is plain files in your repo.

[![The workbench loop: who acts, what loops back, which file each step leaves](docs/overview.png)](docs/overview.html)

The picture is [docs/overview.html](docs/overview.html). Everything else (file layout, dashboard, parts and handoff, models, project checks, requirements, updating) is in [docs/reference.md](docs/reference.md).

## Install

**Antigravity (`agy`):**

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
mkdir -p ~/.gemini/config/plugins
ln -s ~/workbench ~/.gemini/config/plugins/workbench   # or .agents/plugins/workbench per project
ln -s ~/workbench/bin/workbench ~/.local/bin/          # the dashboard command (needs uv)
```

**Claude Code:**

```sh
git clone https://github.com/RaandRB/workbench ~/workbench
claude plugin marketplace add ~/workbench
claude plugin install workbench@workbench
ln -s ~/workbench/bin/workbench ~/.local/bin/          # the dashboard command (needs uv)
```

In a project: `/workbench:setup`, then `/workbench:frame`, then `workbench` from the project root opens the dashboard at http://localhost:8765.

## Commands

| Command | What it does |
|---|---|
| `/workbench:setup` | the `workbench/` folder and an AGENTS.md (or CLAUDE.md) section (once per project) |
| `/workbench:frame` | purpose, README stages, SPEC skeleton, first draft cards (once; again to add a stage) |
| `/workbench:scope` | the questions that block an area, as draft cards |
| `/workbench:research` | options, a recommendation and an independent challenge per kept card |
| `/workbench:record` | applies your marks from the board to the repo |
| `/workbench:design` | where each piece goes, what it reuses, what it deletes; reviewed |
| `/workbench:brief` | the page you approve and the build follows |
| `/workbench:revise` | answers your comments on a brief or an audit, and questions in a build note |
| `/workbench:build` | one part of an approved brief; `... fix` applies the audit findings you picked |
| `/workbench:audit` | independent check of the parts built since the last audit |
| `/workbench:spec` | SPEC and README describe what was built; closes the work |

| Terminal | What it does |
|---|---|
| `workbench` | the dashboard (`--port`, `--agent agy\|claude`, `--env NAME=value`) |
| `workbench check` | the decision docs agree, plus the project's `board.checks` |
| `workbench card --list`, `workbench card A1 A2` | cards one line each, or just the named cards |
| `workbench note workbench/builds/<note> next\|part <k>` | one section (`## Next` or `## Part <k>`) of a build note |
| `workbench answers workbench/builds/<note>` | your latest answer to each open item of a build note |
| `workbench tidy` | drops stale launch files in `.workbench/` |
| `workbench init [--root <name>]`, `workbench root`, `workbench migrate` | create, locate or move the workbench folder |

MIT licensed.
