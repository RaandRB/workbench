# workbench: to do

- **Build note per part.** Split `workbench/builds/<name>.md` into `workbench/builds/<name>/part-k.md` plus `next.md`, so a session reads only its part and `## Next`, and a bad write can damage one part only. Touches the board's note parsing (ticks, active part, parts view, fixes and audit links, live strip), `workbench check`, build_pulse.py's hook and note guard, the build/fix/audit skills, the note template and an eval. Do it at a stage boundary, not mid-stage. (First step done: `workbench note <note> next|part <k>` prints one section.)

## Done

- **`workbench note <note> next|part <k>`.** Prints `## Next` or `## Part <k>` with its line range, mirroring `workbench card`.
- **Note guard, stricter.** `board/build_pulse.py` now also undoes any write that removes or unticks an already-ticked `- [x]` statement.
