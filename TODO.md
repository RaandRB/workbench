# workbench: to do

- **Build note per part.** Split `workbench/builds/<name>.md` into `workbench/builds/<name>/part-k.md` plus `next.md`, so a session reads only its part and `## Next`, and a bad write can damage one part only. Touches the board's note parsing (ticks, active part, parts view, fixes and audit links, live strip), `workbench check`, build_pulse.py's hook and note guard, the build/fix/audit skills, the note template and an eval. Do it at a stage boundary, not mid-stage. A cheaper first step: `workbench note <note> next|part k` printing one section, as `workbench card` does.
- **Note guard, stricter.** Also undo a write that removes a ticked statement (today only a dropped `## ` section or a note under 60% of its size is undone).
