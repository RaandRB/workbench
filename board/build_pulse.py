#!/usr/bin/env python3
"""PostToolUse hook for a build session: keep the dashboard current without relying on the model.

The dashboard launches a build session with --settings naming this hook, and sets WORKBENCH_NOTE (the build note) and
WORKBENCH_PULSE (a json file); without them it does nothing. After every tool call it records what was just done (and the last test summary)
in the pulse file, which the dashboard shows. When the build note has not changed for NUDGE_MIN minutes and a part is being built
(a Status: building line), it adds a line to the session's context asking it to update the note's ticks and Status line,
at most once per NUDGE_MIN minutes and UNANSWERED times in a row without a note change.

Context handoff: once the session's context passes CTX_LIMIT tokens, it asks the session (once) to finish the statement it
is on, write a Resume: line in the note's ## Next and end its turn. Run as a Stop hook (--stop), it then flags
WORKBENCH_RELAUNCH and ends the claude process; the launch script sees the flag and starts a fresh session on the same part.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

NUDGE_MIN = 10        # the note is untouched this long
TEST_MIN = 5         # or tests passed this long ago and the note has not changed since
UNANSWERED = 2       # reminders in a row with no note change before they stop
CTX_LIMIT = int(os.environ.get("WORKBENCH_CTX_LIMIT") or 120_000)  # tokens in context before the session hands off (set per model with --env)
HANDOFF = ("Your context is at {k}k tokens, so this part continues in a fresh session that starts by itself. Finish the statement "
           "you are on (if a long run is in flight, wait for it to end with one blocking wait, not repeated checks; do not start a new one), then: tick what passes, fill "
           "## Record, rewrite ## Next with 'Next part' still at this part and a 'Resume:' line saying what is left, the first "
           "step first, and end your turn. Do not ask the user anything: the next session reads Resume and carries on.")
TESTS = re.compile(r"(\d+ (?:passed|failed)[^\n=]*?) in [\d.]+s")


def tail(path: str | None) -> list[str]:
    """The transcript's last 300 KB as lines, read once per hook call."""
    try:
        with open(path or "", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 300_000))
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def last_said(lines: list[str]) -> tuple[str, float | None]:
    """The session's latest line of commentary (its last assistant text block) and when it was said: costs the agent nothing."""
    for ln in reversed(lines):
        if '"assistant"' not in ln or '"text"' not in ln:
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        m = o.get("message") or {}
        if o.get("type") == "assistant" and m.get("role") == "assistant" and isinstance(m.get("content"), list):
            for b in reversed(m["content"]):
                if b.get("type") == "text" and b.get("text", "").strip():
                    try:
                        at = datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).timestamp()
                    except (KeyError, ValueError, AttributeError):
                        at = None
                    return " ".join(b["text"].split())[:1500], at
    return "", None


def context_tokens(lines: list[str]) -> int:
    """Tokens in the session's context at its latest reply, from the usage the transcript records."""
    for ln in reversed(lines):
        if '"usage"' not in ln:
            continue
        try:
            u = (json.loads(ln).get("message") or {}).get("usage") or {}
        except ValueError:
            continue
        if u:
            return sum(u.get(k, 0) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return 0


def has_resume(note: str) -> bool:
    try:
        text = Path(note).read_text(encoding="utf-8")
    except OSError:
        return False
    m = re.search(r"^## Next\b(.*?)(?=^## |\Z)", text, re.M | re.S)
    return bool(m and re.search(r"^\s*-?\s*Resume:", m[1], re.M))


def claude_pid() -> int | None:
    """The claude process this hook runs under: walk up the parents."""
    pid = os.getppid()
    for _ in range(8):
        try:
            argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0].decode()
            if Path(argv0).name == "claude":
                return pid
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return None
        if pid <= 1:
            return None
    return None


def on_stop() -> None:
    """Stop hook: after a context handoff was asked for, relaunch once Resume is written, else ask for it once."""
    note, pulse, flag = (os.environ.get(k) for k in ("WORKBENCH_NOTE", "WORKBENCH_PULSE", "WORKBENCH_RELAUNCH"))
    if not (note and pulse and flag):
        return
    try:
        ev = json.load(sys.stdin)
        st = json.loads(Path(pulse).read_text())
    except (OSError, ValueError):
        return
    if st.get("handoff") != ev.get("session_id"):
        return
    if has_resume(note):
        Path(flag).parent.mkdir(parents=True, exist_ok=True)
        Path(flag).write_text(str(time.time()))
        if (pid := claude_pid()):                      # end the session a moment after this hook returns
            subprocess.Popen(["sh", "-c", f"sleep 2; kill -TERM {pid}"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif not ev.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": "Context handoff pending: write the Resume: line in ## Next now "
                          "(or, if a run is in flight, keep waiting on it and hand off when it ends)."}))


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
    st = dict(old, at=now, what=what, repeat=old.get("repeat", 0) + 1 if old.get("what") == what else 1)
    lines = tail(ev.get("transcript_path"))
    said, said_at = last_said(lines)
    if said:
        st.update(said=said, said_at=said_at or old.get("said_at") if said == old.get("said") else said_at or now)
    hits = TESTS.findall(json.dumps(ev.get("tool_response", ""))[-20000:].replace("\\n", "\n"))
    if hits:
        st.update(tests=hits[-1], tests_at=now)
    n = Path(note)
    note_at = n.stat().st_mtime if n.exists() else 0
    tests_at = float(st.get("tests_at") or 0)
    after_tests = "passed" in st.get("tests", "") and tests_at > note_at and now - tests_at > TEST_MIN * 60
    gap = (TEST_MIN if after_tests else NUDGE_MIN) * 60
    # a reminder only while a part is being built (a fix or one-off session has no statements to tick), and at most
    # UNANSWERED times in a row: a session that is waiting on a long run has nothing to write
    building = not n.exists() or "Status: building" in n.read_text(errors="replace")
    unanswered = 0 if note_at > old.get("nudged", 0) else old.get("unanswered", 0)
    stale = (building and unanswered < UNANSWERED and (after_tests or now - note_at > NUDGE_MIN * 60)
             and now - old.get("nudged", 0) > gap)
    st["unanswered"] = unanswered + 1 if stale else unanswered
    if stale:
        st["nudged"] = now
    tokens = context_tokens(lines)
    handoff = tokens > CTX_LIMIT and os.environ.get("WORKBENCH_RELAUNCH") and st.get("handoff") != ev.get("session_id")
    if handoff:
        st["handoff"] = ev.get("session_id")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st))
    if handoff:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
              "additionalContext": HANDOFF.format(k=tokens // 1000)}}))
    elif stale:
        mins = int((now - note_at) / 60) if note_at else None
        msg = (f"The build note {note} has not changed for {mins} minutes" if mins is not None else f"There is no build note at {note} yet")
        if after_tests:
            msg += " since before the last passing test run"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext":
              msg + ". The user follows the build from it. Edit only the lines that changed (the Edit tool; never rewrite the "
              "note whole): tick each statement whose test passes, and set Status: to what you are doing, in one line. Then carry on."}}))


if __name__ == "__main__":
    on_stop() if "--stop" in sys.argv else main()
