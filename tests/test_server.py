"""Truth tests for the dashboard server: the JSON the front end reads and the routes that write.
Run: uv run --with pytest --with pyyaml pytest tests"""
import json
import socket
import subprocess
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parents[1] / "bin" / "workbench"
YAML = """
board: {root: workbench}
groups: [{id: a, prefix: A, title: Curves}]
decisions:
  - {id: A1, title: Pick a curve, question: Which curve?, status: open, group: a, options: [{key: x, label: One}, {key: y, label: Two}], rec: x}
  - {id: A2, title: Settled thing, question: q, status: decided, group: a, choice: x, options: [{key: x, label: One}]}
"""
BRIEF = "# Brief: trades\n\nCards: A2.\n\n## Part 1: trades\n\nDelivers: Trades\n\n**Cards:** A2.\n\n- Trades are listed.\n"
NOTE = "# Build\n\n## Part 1: trades\n\nStatus: in progress.\n\n## Next\n\nNext part: 1\n\n- Open:\n  1. Pay date or ex date?\n"


@pytest.fixture
def server(tmp_path):
    wb = tmp_path / "workbench"
    for d in ("designs", "briefs", "builds", "audits"):
        (wb / d).mkdir(parents=True)
    (wb / "decisions.yaml").write_text(textwrap.dedent(YAML))
    (wb / "designs" / "2026-12-01-trades.md").write_text("# Trades design\n")
    (wb / "briefs" / "2026-12-01-trades.md").write_text(BRIEF)
    (wb / "builds" / "2026-12-01-trades.md").write_text(NOTE)
    (tmp_path / "README.md").write_text("# P\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([str(BIN), "--port", str(port)], cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/key", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    yield tmp_path, base
    proc.terminate()
    proc.wait()


def get(base, path):
    return urllib.request.urlopen(base + path).read().decode()


def post(base, path, body):
    data = body if isinstance(body, str) else json.dumps(body)
    return urllib.request.urlopen(urllib.request.Request(base + path, data=data.encode(), method="POST")).read().decode()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def status(base, path):
    try:
        urllib.request.build_opener(NoRedirect).open(base + path)
    except urllib.error.HTTPError as ex:
        return ex.code, ex.headers.get("Location")
    return 200, None


def test_state_lists_cards_and_work(server):
    _, base = server
    st = json.loads(get(base, "/api/state"))
    assert {c["id"]: c["status"] for c in st["cards"]} == {"A1": "open", "A2": "decided"}
    assert [w["name"] for w in st["works"]] == ["2026-12-01-trades"]
    assert any(t["need"] == "you" for t in st["todo"])             # the open card waits for the user


def test_nothing_waiting_still_offers_the_next_step(server):
    root, base = server
    (root / "workbench" / "decisions.yaml").write_text("board: {root: workbench}\ngroups: [{id: a, prefix: A, title: Curves}]\ndecisions: []\n")
    for d in ("briefs", "builds", "designs"):
        for f in (root / "workbench" / d).glob("*"):
            f.unlink()
    (root / "README.md").write_text("# P\n\n### Stage 1: Core\n\n- [x] Done thing\n\n### Stage 2: Risk page\n\n- [ ] First item\n- [ ] Second item\n")
    todo = json.loads(get(base, "/api/state"))["todo"]
    assert len(todo) == 1 and todo[0]["actions"][0]["action"] == "scope"
    assert "Risk page" in todo[0]["actions"][0]["arg"] and "First item" in todo[0]["actions"][0]["arg"]
    (root / "README.md").write_text("# P\n\n### Stage 1: Core\n\n- [x] Done thing\n")
    todo = json.loads(get(base, "/api/state"))["todo"]
    assert [t["actions"][0]["action"] for t in todo] == ["frame"]


def test_the_front_end_is_served_at_the_root(server):
    _, base = server
    assert "<title>workbench</title>" in get(base, "/")
    assert "export" in get(base, "/read.js")


def test_old_pages_redirect_into_the_front_end(server):
    _, base = server
    assert status(base, "/cards") == (302, "/#/cards")
    assert status(base, "/library") == (302, "/#/docs")
    assert status(base, "/doc/workbench/briefs/2026-12-01-trades.md")[1] == "/#/doc/workbench/briefs/2026-12-01-trades.md"


def test_a_second_send_adds_to_the_inbox(server):
    root, base = server
    post(base, "/inbox", "A1: CHOICE x")
    post(base, "/inbox", "A2: KEEP")
    text = (root / ".workbench" / "inbox.md").read_text()
    assert "A1: CHOICE x" in text and "A2: KEEP" in text and "\n---\n" in text


def test_approve_writes_the_approved_line(server):
    root, base = server
    post(base, "/approve", {"path": "workbench/briefs/2026-12-01-trades.md"})
    assert "Approved:" in (root / "workbench" / "briefs" / "2026-12-01-trades.md").read_text()
    st = json.loads(get(base, "/api/state"))
    assert st["works"][0]["approved"]


def test_comment_and_answer_are_stored_and_shown(server):
    root, base = server
    post(base, "/comment", {"path": "workbench/briefs/2026-12-01-trades.md", "text": "Split part 1."})
    assert "Split part 1." in (root / ".workbench" / "comments" / "2026-12-01-trades.md").read_text()
    post(base, "/answer", {"build": "workbench/builds/2026-12-01-trades.md", "question": "Pay date or ex date?", "text": "Pay date.", "kind": "answer"})
    w = json.loads(get(base, "/api/state"))["works"][0]
    assert "Pay date." in json.dumps(w["questions"])


def test_a_document_comes_back_with_what_it_belongs_to(server):
    _, base = server
    d = json.loads(get(base, "/api/doc?path=workbench/briefs/2026-12-01-trades.md"))
    assert d["type"] == "md" and "Brief: trades" in d["text"]
    assert "2026-12-01-trades" in json.dumps(d["belongs"])             # it names the piece of work it belongs to
    assert d["comments"]["kind"] == "brief"                           # and takes comments


def test_documents_outside_the_project_are_refused(server):
    _, base = server
    for p in ("/etc/passwd", "../../etc/passwd"):
        with pytest.raises(urllib.error.HTTPError):
            get(base, "/api/doc?path=" + p)


def test_bare_string_and_dict_links_do_not_break_state(server):
    root, base = server
    (root / "workbench" / "notes").mkdir(exist_ok=True)
    (root / "workbench" / "notes" / "2026-12-06-topic.md").write_text("# Topic\n")
    (root / "workbench" / "decisions.yaml").write_text(
        "board: {root: workbench}\n"
        "groups: [{id: a, prefix: A, title: Curves}]\n"
        "decisions:\n"
        "  - id: A1\n"
        "    group: a\n"
        "    status: open\n"
        "    title: Bare link card\n"
        "    context: Single string context\n"
        "    challenge: Single string challenge\n"
        "    links:\n"
        "      - /doc/workbench/notes/2026-12-06-topic.md\n"
        "      - {label: Dict note, url: /doc/workbench/notes/2026-12-06-topic.md}\n"
        "      - ['Pair note', '/doc/workbench/notes/2026-12-06-topic.md']\n"
    )
    st = json.loads(get(base, "/api/state"))
    cards = {c["id"]: c for c in st["cards"]}
    assert "A1" in cards
    assert [l["title"] for l in cards["A1"]["links"]] == ["2026-12-06-topic", "Dict note", "Pair note"]
    assert all(l["explainer"] for l in cards["A1"]["links"])
    assert cards["A1"]["context"] == ["Single string context"]
    assert cards["A1"]["challenge"] == ["Single string challenge"]
