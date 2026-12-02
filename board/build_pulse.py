#!/usr/bin/env python3
"""PostToolUse hook for a build session: keep the dashboard current without relying on the model.

The dashboard launches a build session with --settings naming this hook, and sets WORKBENCH_NOTE (the build note) and
WORKBENCH_PULSE (a json file); without them it does nothing. After every tool call it records what was just done (and the last test summary)
in the pulse file, which the dashboard shows. When the build note has not changed for NUDGE_MIN minutes, it adds a line
to the session's context asking it to update the note's ticks and Status line, at most once per NUDGE_MIN minutes.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

NUDGE_MIN = 5         # the note is untouched this long
TEST_MIN = 3         # or tests passed this long ago and the note has not changed since
TESTS = re.compile(r"(\d+ (?:passed|failed)[^\n=]*?) in [\d.]+s")


def last_said(path: str | None) -> str:
    """The session's latest line of commentary (its last assistant text block), read from the end of the transcript: costs the agent nothing."""
    try:
        with open(path or "", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 300_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for ln in reversed(lines):
        if '"assistant"' not in ln or '"text"' not in ln:
            continue
        try:
            m = json.loads(ln).get("message") or {}
        except ValueError:
            continue
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            for b in reversed(m["content"]):
                if b.get("type") == "text" and b.get("text", "").strip():
                    return " ".join(b["text"].split())[:1500]
    return ""


def main() -> None:
    note, pulse = os.environ.get("WORKBENCH_NOTE"), os.environ.get("WORKBENCH_PULSE")
    if not (note and pulse):
        return
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    what = inp.get("file_path") or inp.get("description") or inp.get("command") or ""
    what = f"{tool}: {str(what).splitlines()[0][:100]}" if what else tool
    p = Path(pulse)
    try:
        old = json.loads(p.read_text())
    except (OSError, ValueError):
        old = {}
    now = time.time()
    st = dict(old, at=now, what=what)
    if said := last_said(ev.get("transcript_path")):
        st["said"] = said
    hits = TESTS.findall(json.dumps(ev.get("tool_response", ""))[-20000:].replace("\\n", "\n"))
    if hits:
        st.update(tests=hits[-1], tests_at=now)
    n = Path(note)
    note_at = n.stat().st_mtime if n.exists() else 0
    tests_at = st.get("tests_at", 0)
    after_tests = "passed" in st.get("tests", "") and tests_at > note_at and now - tests_at > TEST_MIN * 60
    gap = (TEST_MIN if after_tests else NUDGE_MIN) * 60
    stale = (after_tests or now - note_at > NUDGE_MIN * 60) and now - old.get("nudged", 0) > gap
    if stale:
        st["nudged"] = now
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st))
    if stale:
        mins = int((now - note_at) / 60) if note_at else None
        msg = (f"The build note {note} has not changed for {mins} minutes" if mins is not None else f"There is no build note at {note} yet")
        if after_tests:
            msg += " since before the last passing test run"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext":
              msg + ". The user follows the build from it. Now, in one edit: tick each statement whose test passes, "
              "add sub-steps for work in progress if a statement is large, and set Status: to what you are doing. Then carry on."}}))


if __name__ == "__main__":
    main()
