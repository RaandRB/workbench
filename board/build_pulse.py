#!/usr/bin/env python3
"""PostToolUse hook for a build session: keep the dashboard current without relying on the model.

The dashboard launches a build session with --settings naming this hook, and sets WORKBENCH_NOTE (the build note) and
WORKBENCH_PULSE (a json file); without them it does nothing. After every tool call it records what was just done (and the last test summary)
in the pulse file, which the dashboard shows. When the build note has not changed for NUDGE_MIN minutes and a part is being built
(a Status: building line), it adds a line to the session's context asking it to update the note's ticks and Status line,
at most once per NUDGE_MIN minutes and UNANSWERED times in a row without a note change.

Context handoff (opt-in via WORKBENCH_AUTO_CHAIN=1, off by default): once the session's context passes CTX_LIMIT tokens, it asks the session (once) to finish the statement it
is on, write a Resume: line in the note's ## Next and end its turn. Run as a Stop hook (--stop), it decides whether a fresh
session carries on by itself: after a context handoff; after the session wrote a new Resume: at a natural boundary (an
earlier part's leftovers done); or after it finished its part when no audit is due next. It then writes the next session's
prompt to WORKBENCH_RELAUNCH and ends the claude process; the launch script reads the flag and starts that session. Open
questions for the user, or the user typing in the session, stop the chain.

Idle file: the Stop hook (--idle) writes WORKBENCH_IDLE, a prompt (--busy) or a tool call removes it; the dashboard shows
"working" only without it, so a finished session whose tab is still open no longer blinks.

Note guard: after every tool call it keeps a copy of the build note; a write that drops sections, shrinks the note over 40%,
or removes an already-ticked '- [x]' statement is undone from the copy and the session is told to redo its change with Edit.
"""
import collections
import json
import shutil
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
CTX_LIMIT = int(os.environ.get("WORKBENCH_CTX_LIMIT") or 200_000)  # tokens in context before the session hands off (set per model with --env)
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


def next_body(text: str) -> str:
    m = re.search(r"^## Next\b(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m[1] if m else ""


def resume_text(text: str) -> str:
    m = re.search(r"^\s*-?\s*Resume:(.*)$", next_body(text), re.M)
    return m[1].strip() if m else ""


def next_part(text: str) -> tuple[int, int] | None:
    m = re.search(r"^Next part:\s*(\d+)\s*of\s*(\d+)", next_body(text), re.M)
    return (int(m[1]), int(m[2])) if m else None


def open_empty(text: str) -> bool:
    """No question waits on the user: no Open line, or one that says nothing/none, with no items under it."""
    body = next_body(text)
    m = re.search(r"^\s*-?\s*Open:(.*?)(?=^\s*-\s+\w+:|\Z)", body, re.M | re.S)
    if not m:
        return True
    head, rest = (m[1].split("\n", 1) + [""])[:2]
    return bool(re.match(r"\s*(nothing|none|no open)\b", head, re.I)) and not re.search(r"^\s*\d+\.\s", rest, re.M)


def audit_due(note_text: str, k: int, n: int) -> bool:
    """An audit falls after part k: the brief's 'Audits after parts:' line names it, or k is the last part."""
    if k >= n:
        return True
    try:
        brief = Path(b).read_text(encoding="utf-8") if (b := brief_of(note_text)) else ""
    except OSError:
        return True
    a = re.search(r"^Audits after parts?:\s*([\d,\s and]+)", brief, re.M)
    return bool(a and k in {int(x) for x in re.findall(r"\d+", a[1])})


def brief_of(note_text: str) -> str | None:
    m = re.search(r"^Brief:\s*\[?([^\]\s()]+\.md)", note_text, re.M)
    return m[1] if m else None


def user_spoke(path: str | None) -> bool:
    """The user typed in this session after its opening prompt: they are at the keyboard, so no relaunch on their behalf."""
    n = 0
    try:
        with open(path or "", encoding="utf-8", errors="replace") as f:
            for ln in f:
                if '"type":"user"' not in ln.replace(" ", ""):
                    continue
                try:
                    o = json.loads(ln)
                except ValueError:
                    continue
                c = (o.get("message") or {}).get("content")
                if o.get("type") == "user" and isinstance(c, str) and not o.get("isMeta") and not c.lstrip().startswith("<"):
                    n += 1
    except OSError:
        return False
    return n > 0


def auto_chain_enabled() -> bool:
    """Auto-chaining (process kill + relaunch loop) is opt-in via WORKBENCH_AUTO_CHAIN=1 (off by default)."""
    return os.environ.get("WORKBENCH_AUTO_CHAIN") == "1"


def headings(text: str) -> int:
    return len(re.findall(r"^## ", text, re.M))


def ticked_statements(text: str) -> list[str]:
    """Normalized already-ticked '- [x]' (or '- [X]') statements in the build note."""
    return [" ".join(m.split()) for m in re.findall(r"^\s*- \[[xX]\]\s+(.+)$", text, re.M)]


def guard_note(note: Path, pulse: Path) -> str:
    """Undo a write that cut sections, shrank the note sharply, or removed an already-ticked '- [x]' statement;
    keep the copy current otherwise. Returns a message or ''."""
    snap = pulse.with_suffix(".note")
    if not note.exists():
        return ""
    cur = note.read_text(encoding="utf-8", errors="replace")
    if snap.exists():
        old = snap.read_text(encoding="utf-8", errors="replace")
        old_t = collections.Counter(ticked_statements(old))
        cur_t = collections.Counter(ticked_statements(cur))
        dropped_ticked = [s for s, n in old_t.items() if cur_t[s] < n]
        reasons = []
        if headings(cur) < headings(old):
            reasons.append(f"cut sections from {headings(old)} to {headings(cur)}")
        if len(cur) < 0.6 * len(old):
            reasons.append(f"shrank from {len(old)} to {len(cur)} chars")
        if dropped_ticked:
            sample = "; ".join(dropped_ticked[:3])
            reasons.append(f"removed {len(dropped_ticked)} already-ticked statement(s) ({sample})")
        if reasons:
            bad = pulse.with_suffix(".cut")
            bad.write_text(cur, encoding="utf-8")
            shutil.copyfile(snap, note)
            return (f"Your last write to the build note {note} {', '.join(reasons)}, so it was "
                    f"put back as it was before that write (what you wrote is in {bad}). Make the change again with the Edit "
                    "tool on just the lines that change; never rewrite the note whole.")
    snap.write_text(cur, encoding="utf-8")
    return ""


def claude_pid() -> int | None:
    """The claude process this hook runs under: walk up the parents (ps, so it works on Linux and macOS)."""
    pid = os.getppid()
    for _ in range(8):
        try:
            ps = lambda f: subprocess.run(["ps", "-o", f + "=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip()
            if Path(ps("comm")).name == "claude":
                return pid
            pid = int(ps("ppid"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if pid <= 1:
            return None
    return None


def on_stop() -> None:
    """Stop hook: start a fresh session by itself when WORKBENCH_AUTO_CHAIN=1 and the work can go on without the user."""
    if not auto_chain_enabled():
        return
    note, pulse, flag = (os.environ.get(k) for k in ("WORKBENCH_NOTE", "WORKBENCH_PULSE", "WORKBENCH_RELAUNCH"))
    if not (note and pulse and flag):
        return
    try:
        ev = json.load(sys.stdin)
        st = json.loads(Path(pulse).read_text())
        text = Path(note).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return
    sid = ev.get("session_id")
    asked = st.get("handoff") == sid                   # the context handoff was asked of this session
    resume = resume_text(text)
    if asked and not resume and not ev.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": "Context handoff pending: write the Resume: line in ## Next now "
                          "(or, if a run is in flight, keep waiting on it and hand off when it ends)."}))
        return
    if not open_empty(text):
        return                                         # a question waits on the user
    if not asked and user_spoke(ev.get("transcript_path")):
        return                                         # the user is in this session: they decide what comes next
    np = next_part(text)
    start = st.get("start_part") if st.get("session") == sid else None
    advanced = bool(np and start and np[0] > start)
    if asked or (resume and resume != (st.get("start_resume") or "")):
        go = True                                      # a handoff, by the hook or at a boundary the session chose
    elif advanced and np and not resume:
        go = not audit_due(text, np[0] - 1, np[1])      # the part is done: the next one starts unless an audit comes first
    else:
        go = False
    if not go:
        return
    brief = brief_of(text)
    prompt = f"/workbench:build {brief}" + (f" part {np[0]} of {np[1]}" if np else "") if brief else ""
    Path(flag).parent.mkdir(parents=True, exist_ok=True)
    Path(flag).write_text(prompt)
    if (pid := claude_pid()):                          # end the session a moment after this hook returns
        subprocess.Popen(["sh", "-c", f"sleep 2; kill -TERM {pid}"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def set_idle(idle: bool) -> None:
    """The dashboard counts a session as working only while its idle file is absent: the Stop hook writes it (the turn is
    over: the session waits for the user, or is done), the user's next prompt and every tool call remove it."""
    f = os.environ.get("WORKBENCH_IDLE")
    if not f:
        return
    p = Path(f)
    if idle:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(int(time.time())))
    else:
        p.unlink(missing_ok=True)


def main() -> None:
    set_idle(False)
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
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads(p.read_text())
    except (OSError, ValueError):
        old = {}
    now = time.time()
    sid = ev.get("session_id")
    if old.get("session") != sid:                      # this session's starting point, for the Stop hook
        try:
            t = Path(note).read_text(encoding="utf-8")
        except OSError:
            t = ""
        np = next_part(t)
        old = dict(old, session=sid, start_part=np[0] if np else None, start_resume=resume_text(t))
    guarded = guard_note(Path(note), p)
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
    handoff = tokens > CTX_LIMIT and auto_chain_enabled() and os.environ.get("WORKBENCH_RELAUNCH") and st.get("handoff") != ev.get("session_id")
    if handoff:
        st["handoff"] = ev.get("session_id")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st))
    if guarded or handoff:
        msg = " ".join(x for x in (guarded, HANDOFF.format(k=tokens // 1000) if handoff else "") if x)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
    elif stale:
        mins = int((now - note_at) / 60) if note_at else None
        msg = (f"The build note {note} has not changed for {mins} minutes" if mins is not None else f"There is no build note at {note} yet")
        if after_tests:
            msg += " since before the last passing test run"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext":
              msg + ". The user follows the build from it. Edit only the lines that changed (the Edit tool; never rewrite the "
              "note whole): tick each statement whose test passes, and set Status: to what you are doing, in one line. Then carry on."}}))


if __name__ == "__main__":
    if "--idle" in sys.argv:
        set_idle(True)
    elif "--busy" in sys.argv:
        set_idle(False)
    else:
        on_stop() if "--stop" in sys.argv else main()
