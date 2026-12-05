"""Focused unit tests for agy/claude backends, opt-in auto-chaining, and stricter note guard.
Run: uv run --with pytest --with pyyaml pytest tests"""
import io
import json
import sys
import textwrap
from pathlib import Path

import pytest

BOARD_DIR = Path(__file__).resolve().parents[1] / "board"
if str(BOARD_DIR) not in sys.path:
    sys.path.insert(0, str(BOARD_DIR))

import api
import board
import build_pulse


@pytest.fixture
def temp_board(tmp_path, monkeypatch):
    """Point board.py globals at a fresh temporary project."""
    wb = tmp_path / "workbench"
    for d in ("designs", "briefs", "builds", "audits"):
        (wb / d).mkdir(parents=True)
    (wb / "decisions.yaml").write_text(textwrap.dedent("""\
        board: {root: workbench}
        groups: [{id: a, prefix: A, title: Core}]
        decisions:
          - {id: A1, title: T, question: Q, status: decided, group: a, choice: x, options: [{key: x, label: One}]}
    """))
    brief = wb / "briefs" / "2026-12-05-demo.md"
    brief.write_text("# Demo\n\nApproved: 2026-12-05\n\nCards: A1.\n\n## Part 1: one\n\n**What it must do.**\n- First.\n\n## Part 2: two\n\n**What it must do.**\n- Second.\n")
    monkeypatch.setattr(board, "ROOT", tmp_path)
    monkeypatch.setattr(board, "STATE", tmp_path / ".workbench")
    monkeypatch.setattr(board, "INBOX", tmp_path / ".workbench" / "inbox.md")
    monkeypatch.setattr(board, "COMMENTS", tmp_path / ".workbench" / "comments")
    monkeypatch.setattr(board, "ANSWERS", tmp_path / ".workbench" / "answers")
    monkeypatch.setattr(board, "ENV", {})
    monkeypatch.setattr(board, "AGENT", None)
    board.locate()
    return tmp_path, "workbench/briefs/2026-12-05-demo.md"


def test_agent_selection_precedence(monkeypatch):
    monkeypatch.setattr(board, "AGENT", None)
    monkeypatch.delenv("WORKBENCH_AGENT", raising=False)
    monkeypatch.setattr(board.shutil, "which", lambda name: "/usr/bin/agy" if name == "agy" else None)
    assert board.agent_name() == "agy"

    monkeypatch.setattr(board.shutil, "which", lambda name: None)
    assert board.agent_name() == "claude"

    monkeypatch.setenv("WORKBENCH_AGENT", "agy")
    assert board.agent_name() == "agy"

    monkeypatch.setattr(board, "AGENT", "claude")
    assert board.agent_name() == "claude"


def test_agent_command_agy_and_claude():
    assert board.agent_command("/workbench:build b.md", model_name="gemini-4-hydrogen-medium", backend="agy") == "agy --model gemini-4-hydrogen-medium -i '/workbench:build b.md'"
    assert board.agent_command("", backend="agy") == "agy"
    assert board.agent_command("/workbench:build b.md", resume="sid-1", model_name="gemini-4-neon-low", backend="agy") == "agy --resume sid-1"

    assert board.agent_command("/workbench:build b.md", model_name="sonnet", backend="claude") == "claude --model sonnet '/workbench:build b.md'"
    assert board.agent_command("/workbench:build b.md", resume="sid-1", model_name="sonnet", backend="claude") == "claude --resume sid-1"


def test_agy_model_tiers_no_carbon_no_high(monkeypatch):
    for k in ("WORKBENCH_AGY_MODEL_LOW", "WORKBENCH_AGY_MODEL_MED", "WORKBENCH_AGY_MODEL_JUDGMENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(board, "ENV", {})

    for act in ("setup", "record", "scope", "revise", "spec"):
        m = board.agy_model(act)
        assert m == "gemini-4-hydrogen-low"
        assert "carbon" not in m and "high" not in m
    for act in ("brief", "build", "fix", "audit"):
        m = board.agy_model(act)
        assert m == "gemini-4-hydrogen-medium"
        assert "carbon" not in m and "high" not in m
    for act in ("frame", "research", "design"):
        m = board.agy_model(act)
        assert m == "gemini-4-neon-low"
        assert "carbon" not in m and "high" not in m
    assert board.agy_model("build", part_model="opus") == "gemini-4-neon-low"
    assert board.agy_model("build", part_model="gemini-4-hydrogen-low") == "gemini-4-hydrogen-low"


def test_launch_script_agy_vs_claude_and_auto_chain(temp_board, monkeypatch):
    root, brief = temp_board
    monkeypatch.setattr(board.shutil, "which", lambda name: None)
    monkeypatch.setattr(board.sys, "platform", "linux")
    monkeypatch.delenv("WORKBENCH_AUTO_CHAIN", raising=False)

    # 1. agy build launch: uses `agy --model gemini-4-hydrogen-medium -i`, skips Claude-only flags and relaunch loop
    monkeypatch.setattr(board, "AGENT", "agy")
    msg = board.launch("build", brief)
    script = Path(msg.split("Run: bash ")[1])
    txt = script.read_text()
    assert "agy --model gemini-4-hydrogen-medium -i '/workbench:build workbench/briefs/2026-12-05-demo.md part 1 of 2'" in txt
    assert "--settings" not in txt
    assert "--session-id" not in txt
    assert "WORKBENCH_RELAUNCH" not in txt

    # 2. agy resume launch: uses `agy --resume <id>`
    sess = root / ".workbench" / "sessions" / "build--2026-12-05-demo.md"
    sess.parent.mkdir(parents=True, exist_ok=True)
    sess.write_text("sess-agy-42\n")
    msg = board.launch("resume", f"build:{brief}")
    txt = Path(msg.split("Run: bash ")[1]).read_text()
    assert "agy --resume sess-agy-42" in txt
    assert "--settings" not in txt

    # 3. claude build launch with default WORKBENCH_AUTO_CHAIN (off): no relaunch loop
    monkeypatch.setattr(board, "AGENT", "claude")
    msg = board.launch("build", brief)
    txt = Path(msg.split("Run: bash ")[1]).read_text()
    assert "claude --settings" in txt
    assert '--session-id "$sid"' in txt
    assert "--model sonnet" in txt
    assert "WORKBENCH_RELAUNCH" not in txt
    assert "for n in $(seq 1 12)" not in txt

    # 4. claude build launch with WORKBENCH_AUTO_CHAIN=1: includes relaunch loop
    monkeypatch.setenv("WORKBENCH_AUTO_CHAIN", "1")
    msg = board.launch("build", brief)
    txt = Path(msg.split("Run: bash ")[1]).read_text()
    assert "export WORKBENCH_RELAUNCH=" in txt
    assert "for n in $(seq 1 12)" in txt


def test_api_resume_hint_respects_agent(temp_board, monkeypatch):
    root, brief = temp_board
    sess = root / ".workbench" / "sessions" / "build--2026-12-05-demo.md"
    sess.parent.mkdir(parents=True, exist_ok=True)
    sess.write_text("abc-123\n")
    doc = board.load()
    w = board.work()[0]

    monkeypatch.setattr(board, "AGENT", "agy")
    wj_agy = api.work_json(board, w, doc, [], [])
    hints_agy = [a.get("hint") for a in wj_agy["step"]["actions"] if a.get("action") == "resume"]
    assert hints_agy == ["agy --resume abc-123"]

    monkeypatch.setattr(board, "AGENT", "claude")
    wj_claude = api.work_json(board, w, doc, [], [])
    hints_claude = [a.get("hint") for a in wj_claude["step"]["actions"] if a.get("action") == "resume"]
    assert hints_claude == ["claude --resume abc-123"]


def test_guard_note_rejects_removed_or_unticked_statements(tmp_path):
    note = tmp_path / "demo.md"
    pulse = tmp_path / "demo.json"
    initial = textwrap.dedent("""\
        # Build: demo

        ## Part 1: core

        Status: building
        - [x] First checked statement with plenty of descriptive text here
        - [x] Second checked statement with plenty of descriptive text here
        - [ ] Third unchecked statement with plenty of descriptive text here

        ## Next

        Next part: 1 of 2
        - Open: nothing
    """)
    note.write_text(initial, encoding="utf-8")
    assert build_pulse.guard_note(note, pulse) == ""

    # Ticking a new statement is allowed
    progressed = initial.replace("- [ ] Third", "- [x] Third")
    note.write_text(progressed, encoding="utf-8")
    assert build_pulse.guard_note(note, pulse) == ""
    assert note.read_text(encoding="utf-8") == progressed

    # Removing an already-ticked statement (while keeping all headings and >60% size) is undone
    deleted_line = progressed.replace("- [x] Second checked statement with plenty of descriptive text here\n", "")
    note.write_text(deleted_line, encoding="utf-8")
    msg = build_pulse.guard_note(note, pulse)
    assert "already-ticked" in msg
    assert note.read_text(encoding="utf-8") == progressed
    assert pulse.with_suffix(".cut").read_text(encoding="utf-8") == deleted_line

    # Unticking an already-ticked statement back to [ ] is also undone
    unticked = progressed.replace("- [x] First", "- [ ] First")
    note.write_text(unticked, encoding="utf-8")
    msg = build_pulse.guard_note(note, pulse)
    assert "already-ticked" in msg
    assert note.read_text(encoding="utf-8") == progressed


def test_build_pulse_auto_chain_off_by_default(tmp_path, monkeypatch):
    note = tmp_path / "demo.md"
    pulse = tmp_path / "demo.json"
    flag = tmp_path / "relaunch"
    brief = tmp_path / "brief.md"
    brief.write_text("# Demo\n\nAudits after parts: 2\n")
    note.write_text(f"# Build\n\nBrief: {brief}\n\n## Part 1\n\n- [x] Done\n\n## Next\n\nNext part: 2 of 2\n- Open: nothing\n")
    pulse.write_text(json.dumps({"session": "s1", "start_part": 1, "start_resume": ""}))

    monkeypatch.setenv("WORKBENCH_NOTE", str(note))
    monkeypatch.setenv("WORKBENCH_PULSE", str(pulse))
    monkeypatch.setenv("WORKBENCH_RELAUNCH", str(flag))
    monkeypatch.delenv("WORKBENCH_AUTO_CHAIN", raising=False)

    called = []
    monkeypatch.setattr(build_pulse, "claude_pid", lambda: called.append(True) or None)
    monkeypatch.setattr(build_pulse, "user_spoke", lambda p: False)

    # Off by default: does not write relaunch flag or inspect claude_pid
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "s1"})))
    build_pulse.on_stop()
    assert not flag.exists()
    assert not called

    # Enabled via WORKBENCH_AUTO_CHAIN=1: writes relaunch flag
    monkeypatch.setenv("WORKBENCH_AUTO_CHAIN", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "s1"})))
    build_pulse.on_stop()
    assert flag.exists()
    assert "part 2 of 2" in flag.read_text()
    assert called == [True]
