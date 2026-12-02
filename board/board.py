#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""workbench: a local dashboard for the decide -> design -> brief -> build -> audit -> spec loop.

Run from a project root:   workbench [--port 8765] [--env KEY=VALUE ...]
Check the decision docs:   workbench check
Scaffold a project:        workbench init      (creates only what is missing)

Reads the repo on every request and writes only to .workbench/ (board inbox, comments on briefs, launch scripts) and
to a brief when you press Approve. Conventions (all paths relative to the project root):

    docs/decisions.yaml                 the decision cards (board, groups, decisions)
    docs/designs|briefs|builds|audits/  one file name per piece of work across all four
    docs/notes/                         longer explanations, rendered at /doc/<path>
    docs/charter.md                     purpose, users, non-goals (written by /workbench:frame)
    README.md                           ### sections with - [ ] items are progress; the "## <later>" list is deferred work
    SPEC.md                             what is built; cites decided cards
    reports/*.html                      optional generated pages, served as they are
"""
from __future__ import annotations

import argparse
import html
import http.server
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from build_pulse import NUDGE_MIN                  # the hook beside this file; one number for hook and countdown

import yaml

HERE = Path(__file__).resolve().parent
ROOT = Path.cwd()
DOCS = ROOT / "docs"
YAML = DOCS / "decisions.yaml"
STEPS = {k: DOCS / k for k in ("designs", "briefs", "builds", "audits")}
STATE = ROOT / ".workbench"
INBOX = STATE / "inbox.md"
COMMENTS = STATE / "comments"                          # one thread per brief: your comments, the revise session's replies
ID = re.compile(r"(?<![§\w.])([A-Z]\d{1,2})\b")
SAFE_ARG = re.compile(r"[\w .,:/'?()+=-]{0,400}")
e = html.escape
PORT, ENV = 8765, {}

# ---------------------------------------------------------------- reading the repo

def load() -> dict:
    doc = yaml.load(YAML.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if YAML.exists() else None
    doc = doc or {}
    for k, v in (("board", {}), ("groups", []), ("decisions", [])):
        doc.setdefault(k, v)
    nums = doc["board"].get("numbers")                  # a JSON file of the project's computed numbers; {{a.b:fmt}} in card text reads it
    try:
        S = json.loads((ROOT / nums).read_text(encoding="utf-8")) if nums else None
    except (OSError, ValueError):
        S = None
    return fill_numbers(doc, S) if S is not None else doc


TOKEN = re.compile(r"\{\{\s*([\w.]+?)\s*(?::([^{}]+))?\}\}")


def fill_numbers(x, S):
    """Replace {{path}} or {{path:format}} in every string of the board with the number at that path (a missing one is left as written)."""
    if isinstance(x, str):
        def sub(m):
            v = S
            for k in m.group(1).split("."):
                try:
                    v = v[int(k)] if isinstance(v, list) else v[k]
                except (KeyError, IndexError, ValueError, TypeError):
                    return m.group(0)
            return format(v, m.group(2)) if m.group(2) else str(v)
        return TOKEN.sub(sub, x)
    if isinstance(x, list):
        return [fill_numbers(i, S) for i in x]
    if isinstance(x, dict):
        return {k: fill_numbers(v, S) for k, v in x.items()}
    return x


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def ago(t: float) -> str:
    s = datetime.now().timestamp() - t
    return ("just now" if s < 90 else f"{s / 60:.0f} min ago" if s < 5400 else
            f"{s / 3600:.0f} h ago" if s < 129600 else f"{s / 86400:.0f} days ago")


def fig(p: str) -> str:
    """A card figure: an .svg is inlined (it takes the page's colours), anything else is an image."""
    f = ROOT / p
    if p.endswith(".svg") and f.is_file():
        return f.read_text(encoding="utf-8")
    return f'<img src="/raw/{e(p)}" alt="">'


def plain(t) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", str(t))).replace("\\(", "").replace("\\)", "")


def later_heading(doc) -> str:
    return doc["board"].get("later", "Later")


def stages(doc):
    """README checklists: [(title, [(done, text)])] for each '### ' section and the '## <later>' list."""
    f = ROOT / "README.md"
    if not f.exists():
        return []
    out, cur = [], None
    for ln in f.read_text(encoding="utf-8").splitlines():
        if ln.startswith("### ") or ln.strip() == f"## {later_heading(doc)}":
            cur = (ln.lstrip("# ").strip(), [])
            out.append(cur)
        elif ln.startswith("## "):
            cur = None
        elif cur is not None and (m := re.match(r"\s*- \[([ xX])\] (.*)", ln)):
            cur[1].append((m[1] != " ", re.sub(r"\x60([^\x60]+)\x60", r"\1", m[2])))
    return [s for s in out if s[1]]


def work():
    """One row per piece of work, keyed by file name: design -> brief (Approved:) -> build -> audit -> Spec updated:."""
    out = []
    names = sorted({p.name for k in ("designs", "briefs") for p in STEPS[k].glob("*.md")}, reverse=True)
    for n in names:
        b, d = STEPS["briefs"] / n, STEPS["designs"] / n
        txt = (b if b.exists() else d).read_text(encoding="utf-8")
        title = next((ln.lstrip("# ").strip() for ln in txt.splitlines() if ln.startswith("# ")), Path(n).stem)
        line = lambda key: (m[1].strip() if b.exists() and (m := re.search(rf"^{key}:\s*(.+)$", txt, re.M)) else None)
        have = lambda p: rel(p) if p.exists() else None
        out.append(dict(name=Path(n).stem, title=title, design=have(d), brief=have(b), build=have(STEPS["builds"] / n),
                        audit=have(STEPS["audits"] / n), approved=line("Approved"), spec=line("Spec updated"),
                        comments=comment_state(b), thread=have(COMMENTS / n),
                        audit_comments=comment_state(b, "audit"), audit_thread=have(comments_file(b, "audit")),
                        ids=sorted(set(ID.findall(txt)))))
    return out


def comments_file(brief: Path, kind: str = "") -> Path:
    """The thread on a brief (kind "") or on its audit (kind "audit"): your comments and the revise session's replies."""
    return COMMENTS / (f"audit--{brief.name}" if kind == "audit" else brief.name)


def comment_state(brief: Path, kind: str = ""):
    """None (no comments), "open" (the last entry is a comment not yet answered) or "answered"."""
    f = comments_file(brief, kind)
    heads = re.findall(r"^## (Comment|Reply)\b", f.read_text(encoding="utf-8"), re.M) if f.exists() else []
    return None if not heads else ("open" if heads[-1] == "Comment" else "answered")


def git():
    run = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return dict(branch=run("branch", "--show-current"), dirty=str(len(run("status", "--porcelain").splitlines())),
                last=run("log", "-1", "--format=%h %s (%cr)"))


def state_key() -> str:
    paths = [ROOT / "README.md", ROOT / "SPEC.md", YAML, INBOX, ROOT / ".git" / "HEAD", HERE / "style.css", HERE / "decisions.js", STATE / "running", *(STATE / "running").glob("*"),
             *(p for d in (*STEPS.values(), COMMENTS) for p in d.glob("*.md")), *(ROOT / "reports").glob("*.html")]
    return str(hash(tuple((str(p), p.stat().st_mtime) for p in paths if p.exists())))

# ---------------------------------------------------------------- the build workflow
# Formats the /brief, /build and /audit skills write:
#   brief       "## Part k: title" (one build session each; no parts = one part); "Audits after parts: 2, 6" (the last
#               part is always audited); "## Needs a card before its part" with a table that has Part and Card columns
#   build note  "## Part k" sections with - [ ] / - [x] statements and a Status: line; "Next part: k of n" until complete
#   audit       "## Audit after part k", one section per audit

CARD = re.compile(r"(?<![§\w.])([A-Z]\d{1,2})\b(?!\.\d)")


def parts(brief: str) -> list[tuple[int, str]]:
    return [(int(k), t.strip()) for k, t in re.findall(r"^## Part (\d+):\s*(.+)$", brief, re.M)]


def part_line(brief: str, k: int, key: str) -> str | None:
    """A 'Key: value' line in the brief's ## Part k section (Model: opus), or None."""
    m = re.search(rf"^## Part {k}:[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S)
    v = re.search(rf"^{key}:\s*(\S+)\s*$", m[1], re.M) if m else None
    return v[1].lower() if v else None


def note_shape(note: str) -> list[str]:
    """The build note's layout (note-template.md): parts in order, Fixes headings the dashboard reads, ## Next last."""
    heads = re.findall(r"^## (.+)$", note, re.M)
    bad, last = [], 0
    for h in heads:
        if m := re.match(r"Part (\d+)\b", h):
            if int(m[1]) <= last:
                bad.append(f"part {m[1]} comes after part {last}")
            last = int(m[1])
        elif h.startswith("Fixes") and not re.match(r"Fixes after part \d+$", h):
            bad.append(f"'## {h}' should be '## Fixes after part k'")
        elif h.startswith("Record"):
            bad.append(f"'## {h}': a part's record is '### Record' under its part")
    if "Next" in heads and heads[-1] != "Next":
        bad.append("'## Next' is not the last section")
    return bad


def card_table(brief: str) -> list[tuple[list[int], list[str]]]:
    """Rows of the brief's 'Needs a card before its part' table: (parts, card ids)."""
    m = re.search(r"^## Needs a card[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S)
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in (m[1] if m else "").splitlines()
            if ln.strip().startswith("|")]
    if not rows:
        return []
    head = [h.lower() for h in rows[0]]
    if "part" not in head or "card" not in head:
        return []
    ip, ic = head.index("part"), head.index("card")
    return [([int(x) for x in re.findall(r"\d+", r[ip])], CARD.findall(r[ic]))
            for r in rows[1:] if len(r) > max(ip, ic) and not set(r[0]) <= set("-: ")]


def waiting(brief: str, status: dict[str, str]) -> dict[int, list[str]]:
    """Part -> the cards it needs that are not decided (status: card id -> status)."""
    out: dict[int, list[str]] = {}
    for ps, ids in card_table(brief):
        for k in ps:
            out.setdefault(k, []).extend(i for i in ids if status.get(i) != "decided")
    return {k: v for k, v in out.items() if v}


def brief_statements(brief: str, k: int) -> list[str]:
    """The bullets under '**What it must do.**' in the brief's part k (or in the whole brief if it has no parts)."""
    m = re.search(rf"^## Part {k}:[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S)
    sec = m[1] if m else brief
    m = re.search(r"^\*\*What it must do\.?\*\*[^\n]*\n(.*?)(?=^\*\*|^## |\Z)", sec, re.M | re.S)
    out: list[str] = []
    for ln in (m[1] if m else "").splitlines():
        if ln.startswith("- "):
            out.append(ln[2:].strip())
        elif out and ln.startswith("  ") and ln.strip():
            out[-1] += " " + ln.strip()
        elif out and ln.strip() and not ln.startswith(" "):
            break
    return out


def delivers(brief: str) -> dict[int, list[str]]:
    """Part -> the README checklist items it builds, as named on its 'Delivers:' line (each the start of an item)."""
    out: dict[int, list[str]] = {}
    for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S):
        if (d := re.search(r"^Delivers:\s*(.+)$", m[2], re.M)):
            out[int(m[1])] = [x.strip() for x in d[1].split(";") if x.strip()]
    return out


def match_item(name: str, items: list[str]) -> int | None:
    """Index of the one README item that starts with name (case-insensitive), else None."""
    hits = [i for i, t in enumerate(items) if t.lower().startswith(name.lower())]
    return hits[0] if len(hits) == 1 else None


def stage_items(readme: str, brief: str) -> list[str]:
    """The README checklist items of the '### ' section whose name (before ':') starts the brief's title; all items if none."""
    title = next((ln[2:].strip() for ln in brief.splitlines() if ln.startswith("# ")), "")
    for m in re.finditer(r"^### ([^\n]+)\n(.*?)(?=^##|\Z)", readme, re.M | re.S):
        key = m[1].split(":")[0].strip()
        if key and title.startswith(key):
            return re.findall(r"^- \[[ xX]\] (.+)$", m[2], re.M)
    return re.findall(r"^- \[[ xX]\] (.+)$", readme, re.M)


def item_states(brief: str, note: str | None, audit: str | None, items: list[tuple[bool, str]]) -> list[str]:
    """Each README item of the brief's stage: 'closed' (ticked in README), 'audited', 'built' (every part delivering it
    has all its statements ticked; audited once an audit covers the last of those parts) or '' (not yet)."""
    texts = [t for _, t in items]
    by_item: dict[int, list[int]] = {}
    for k, names in delivers(brief).items():
        for nm in names:
            if (i := match_item(nm, texts)) is not None:
                by_item.setdefault(i, []).append(k)
    ticks = note_parts(note or "")
    built = lambda k: bool(ticks.get(k)) and all(ticks[k])
    plan = audit_plan(brief, note, audit)
    audited = max((d for d in plan["done"] if d <= plan["built"]), default=0) if audit else 0
    out = []
    for i, (done, _) in enumerate(items):
        ks = by_item.get(i, [])
        out.append("closed" if done else "" if not ks or not all(built(k) for k in ks)
                   else "audited" if max(ks) <= audited else "built")
    return out


def note_parts(note: str) -> dict[int, list[bool]]:
    """Build note: part -> its statements, ticked or not."""
    secs = {int(m[1]): m[2] for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", note, re.M | re.S)}
    return {k: [t != " " for t in re.findall(r"^\s*- \[([ xX])\]", s, re.M)] for k, s in secs.items()}


def next_part(note: str) -> int | None:
    m = re.search(r"^Next part:\s*(\d+) of \d+", note, re.M)
    return int(m[1]) if m else None


def resuming(note: str | None) -> bool:
    """The last session stopped inside its part: ## Next has a Resume: line, and Next part names that same part."""
    nxt = re.search(r"^## Next\b(.*?)(?=^## |\Z)", note or "", re.M | re.S)
    return bool(nxt and re.search(r"^\s*-?\s*Resume:", nxt[1], re.M))


def last_built(note: str, n: int) -> int:
    """The last part of an unbroken run from part 1 whose statements are all ticked (a note without a Next line)."""
    ticks, k = note_parts(note), 0
    while k < n and ticks.get(k + 1) and all(ticks[k + 1]):
        k += 1
    return k if ticks else n            # a brief without parts: one part, built once the note exists


def audit_plan(brief: str, note: str | None, audit: str | None) -> dict:
    """built: the last part built; due: parts after which an audit is planned; done: parts audited after;
    pending: an audit due now (the latest due part built and not yet audited), or None; fix: the latest audit has no
    '## Fixes after part k' in the build note yet."""
    n = max((k for k, _ in parts(brief)), default=1)
    m = re.search(r"^Audits after parts?:\s*([\d,\s and]+)", brief, re.M)
    due = {int(x) for x in re.findall(r"\d+", m[1])} if m else set()
    due.add(n)
    done: set[int] = set()
    if audit:
        done |= {int(x) for x in re.findall(r"^## Audit after part (\d+)", audit, re.M)}
    nxt = next_part(note) if note else None
    built = 0 if note is None else nxt - 1 if nxt else last_built(note, n)
    last = max(done, default=0)
    cand = [k for k in due if last < k <= built]
    fixed = {int(x) for x in re.findall(r"^## Fixes after part (\d+)", note or "", re.M)}
    return dict(n=n, built=built, next=nxt, due=sorted(due), done=sorted(done), pending=max(cand) if cand else None,
                fix=bool(done) and last == built and last not in fixed)       # audited, and the fix session has not run


# ---------------------------------------------------------------- the dashboard

def btn(action, label, arg="", primary=False):
    return (f'<button type="button" class="btn{" primary" if primary else ""}" data-launch="{action}" data-arg="{e(arg)}" '
            f'title="Opens a terminal with Claude doing this">{label}</button>')


def cid(d, by_id):
    t = e(plain(by_id[d]["title"])) if d in by_id else ""
    return f'<a class="cid" href="#{d}" title="{t}">{d}</a>'


def running(action, brief):
    """The start time (HH:MM) of a session on this brief that is still running, from the marker its launch script writes."""
    f = STATE / "running" / f"{action}--{Path(brief).name}"
    try:
        pid, started = f.read_text().split()
    except (OSError, ValueError):
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:              # the terminal was closed before claude exited
        f.unlink(missing_ok=True)
        return None
    except (PermissionError, ValueError):
        pass
    return started


def build_progress(brief, note, audit=None):
    """The build's progress per part of the brief: one row per part (its title, the README items it delivers, how many
    of its statements the build note's `## Part k` section has ticked, its audit) and the current part's checklist.
    Empty when the brief is not cut into parts."""
    parts = [(int(k), t) for k, t in re.findall(r"^## Part (\d+):\s*(.+)$", (ROOT / brief).read_text(encoding="utf-8"), re.M)] if brief else []
    if not parts:
        return ""
    txt = (ROOT / note).read_text(encoding="utf-8") if note else ""
    secs = {int(m[1]): m[2] for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", txt, re.M | re.S)}
    def items(sec):                                  # [done, text, sub-steps]; an indented checkbox is a sub-step
        out = []
        for ln in sec.splitlines():
            if (m := re.match(r"(\s*)- \[([ xX])\] (.*)", ln)):
                if m[1] and out:
                    out[-1][2].append([m[2] != " ", m[3]])
                else:
                    out.append([m[2] != " ", m[3], []])
            elif out and ln.startswith("  ") and ln.strip():   # continuation: of the last sub-step if there is one
                (out[-1][2][-1] if out[-1][2] else out[-1])[1] += " " + ln.strip()
        return out
    rows = {k: items(secs.get(k, "")) for k, _ in parts}
    btxt = (ROOT / brief).read_text(encoding="utf-8")
    waits = waiting(btxt, {c["id"]: c.get("status", "open") for c in load()["decisions"]})
    audits = set(audit_plan(btxt, None, None)["due"])
    audited = set(map(int, re.findall(r"^## Audit after part (\d+)", (ROOT / audit).read_text(encoding="utf-8"), re.M))) if audit else set()
    dlv = delivers(btxt)
    full = lambda k: bool(rows[k]) and all(it[0] for it in rows[k])
    cur = next((k for k, _ in parts if not full(k)), None)
    cells, n_done = [], 0
    for k, title in parts:
        its = rows[k]
        done = sum(it[0] for it in its)
        n_done += full(k)
        frac = done / len(its) if its else 0
        status_ = re.search(r"^Status:\s*(.+)$", secs.get(k, ""), re.M)
        state = ("done" if full(k) else "waits" if k in waits else
                 "blocked" if status_ and "blocked" in status_[1].lower() else "now" if k == cur else "")
        tip = (f"Part {k}: {title}" + (f", {done} of {len(its)} statements" if its else ", not started")
               + (f"; waits on {', '.join(waits[k])}" if k in waits else "") + ("; audit after it" if k in audits else ""))
        pill = f'<span class="part {state}{" audit" if k in audits else ""}" title="{e(tip)}"><i style="width:{100 * frac:.0f}%"></i><span>{k}</span></span>'
        where = ("done" if full(k) else f"waits on {', '.join(waits[k])}" if k in waits else
                 "blocked" if state == "blocked" else "building" if k == cur else "not started")
        if its and not full(k):
            where += f", {done} of {len(its)}"
        elif its:
            where += f", {len(its)} statements"
        if k in audits:
            where += " &middot; audited" if k in audited else " &middot; audit after"
        sub = f'<span class="pdel">{e("; ".join(dlv[k]))}</span>' if k in dlv else ""
        cells.append(f'<li class="{state}">{pill}<span class="ptitle">{e(title)}{sub}</span><span class="pstate">{where}</span></li>')
    head = f'<ol class="plist">{"".join(cells)}</ol>'
    if cur is None:
        return head + f'<div class="pmeta">All {len(parts)} parts built.</div>'
    title = dict(parts)[cur]
    its = rows[cur]
    untick = lambda t: re.sub("\x60([^\x60]+)\x60", r"\1", t)
    def li(d, t, subs):
        if not subs:
            return f'<li class="{"done" if d else ""}">{e(untick(t))}</li>'
        inner = "".join(f'<li class="{"done" if sd else ""}">{e(untick(st))}</li>' for sd, st in subs)
        return (f'<li class="group {"done" if d else ""}"><b>{e(untick(t).rstrip(":"))}</b> '
                f'<span class="subcount">{sum(sd for sd, _ in subs)} of {len(subs)} steps</span><ul class="items sub">{inner}</ul></li>')
    lis = "".join(li(*it) for it in its)
    count = f"{sum(it[0] for it in its)} of {len(its)} statements"
    if not its:                                     # not started: show what the brief asks of this part
        planned = brief_statements((ROOT / brief).read_text(encoding="utf-8"), int(cur))
        lis = "".join(f'<li class="planned">{e(untick(t))}</li>' for t in planned)
        count = (f"not started: the {len(planned)} statements the brief sets for it" if planned
                 else "not started, and the brief lists no statements for it")
    if cur in waits:
        count += f" &middot; waits on {', '.join(waits[cur])}: decide on the board first"
    return (head + f'<details class="pnow"><summary>Part {cur}: {e(title)} &middot; {count} &middot; '
            f'{n_done} of {len(parts)} parts done</summary><ul class="items">{lis}</ul></details>')


def live_text(d: dict) -> tuple[str, str, str]:
    """(what it is doing, ticks, when) for the strip, from pulse_data."""
    what = d["said"] or (d["what"].split(": ", 1)[-1][:70] if d["what"] else "waiting for its first step")
    ticks = f'{d["title"].split(":")[0]}: {d["done"]}/{d["total"]} ticked' if d["total"] else d["title"]
    ago_ = lambda s: "" if s is None else f"{s}s ago" if s < 60 else f"{s // 60} min ago"
    return what, ticks, " · ".join(x for x in (ago_(d["since"]), f'tests: {d["tests"]} ({ago_(d["tests_since"])})' if d["tests"] else "") if x)


def live(brief, action):
    """A running build or fix session: a strip the page keeps current by polling /pulse, without a reload."""
    d = pulse_data(brief, action)
    what, ticks, last = live_text(d)
    pct = 100 * d["done"] // d["total"] if d["total"] else 0
    return (f'<div class="live" data-brief="{e(brief)}" data-action="{action}"><span class="dot"></span><b class="l-what" title="{e(d["what"])}">{e(what)}</b>'
            f'<span class="l-bar"><i style="width:{pct}%"></i></span><span class="l-n">{e(ticks)}</span><span class="l-last">{e(last)}</span>'
            f'<span class="l-next" title="The hook asks the build session to update the ticks and Status line of its note at this interval, when its next step runs"></span></div>')


def pulse_data(brief: str, action: str) -> dict:
    """What a running session did last (the pulse file build_pulse.py writes after every tool call) and where its checklist stands:
    the latest '## Fixes after part k' section for a fix, else the first part not fully ticked."""
    name = Path(brief).name
    try:
        p = json.loads((STATE / "pulse" / f"{name}.json").read_text())
    except (OSError, ValueError):
        p = {}
    note = STEPS["builds"] / name
    secs = re.findall(r"^## ((?:Part|Fixes after part) \d+[^\n]*)\n(.*?)(?=^## |\Z)", note.read_text(encoding="utf-8"), re.M | re.S) if note.exists() else []
    if action == "fix":
        secs = [x for x in secs if x[0].startswith("Fixes")][-1:]
    else:
        secs = [x for x in secs if x[0].startswith("Part")]
    ticks = lambda sec: re.findall(r"^- \[([ xX])\]", sec[1], re.M)
    sec = next((x for x in secs if " " in ticks(x) or not ticks(x)), secs[-1] if secs else None)
    t = ticks(sec) if sec else []
    status = re.search(r"^Status:\s*(.+)$", sec[1], re.M) if sec else None
    now = time.time()
    note_at = note.stat().st_mtime if note.exists() else 0
    due = max(note_at, p.get("nudged", 0)) + NUDGE_MIN * 60       # the hook's rule: nudge when both the note and the last nudge are NUDGE_MIN old
    return dict(next_in=max(0, int(due - now)), note_since=int(now - note_at) if note_at else None, title=sec[0] if sec else "", status=status[1].strip("* ") if status else "", done=sum(c != " " for c in t), total=len(t),
                what=p.get("what", ""), said=p.get("said", ""), since=int(now - p["at"]) if p.get("at") else None, tests=p.get("tests", ""),
                tests_since=int(now - p["tests_at"]) if p.get("tests_at") else None)


def next_step(w):
    """What the piece of work needs next: (text, buttons), or None when it is finished. A session that is still open
    (its tab not closed) is named, but the next step's buttons stay: an interactive session stays open after its work."""
    step = _step(w)
    b = w["brief"]
    for a, what in (("build", "A build"), ("fix", "A fix"), ("audit", "An audit"), ("spec", "A spec"), ("revise", "A reply"), ("revise-audit", "A reply to the audit")):
        if b and (t := running(a, b)):
            open_ = (f"{what} session is open (started {t}). If it has finished, close it (/exit); the buttons are for after that. "
                     + (live(b, a) if a in ("build", "fix") else ""))
            if not step:
                return open_, ""
            return open_ + "The work " + step[0], step[1].replace("btn primary", "btn")
    return step


def audit_buttons(w):
    """Read the audit, comment on it (pick findings, ask, disagree), and answer open comments."""
    a = w["audit"]
    if not a:
        return ""
    out = f'<a class="btn" href="/doc/{a}">Audit</a> <a class="btn" href="/doc/{a}#comment">Comment</a> '
    if w["audit_comments"] == "open":
        out += btn("revise-audit", "Answer audit comments", w["brief"], True) + " "
    elif w["audit_thread"]:
        out += f'<a class="btn" href="/doc/{w["audit_thread"]}">Replies</a> '
    return out


def _step(w):
    b = w["brief"]
    if not b:
        return "has a design: write the brief.", btn("brief", "Write the brief", w["design"], True)
    if not w["approved"]:
        read = f'<a class="btn" href="/doc/{b}">Read</a> <a class="btn" href="/doc/{b}#comment">Comment</a> '
        approve = f'<button type="button" class="btn" data-approve="{e(b)}">Approve</button>'
        if w["comments"] == "open":
            return ("has your comments: a session answers them and edits the brief.",
                    read + btn("revise", "Answer comments", b, True) + " " + approve)
        thread = f'<a class="btn" href="/doc/{w["thread"]}">Replies</a> ' if w["thread"] else ""
        return "waits for your approval, or your comments.", read + thread + approve.replace('class="btn"', 'class="btn primary"')
    if not w["build"]:
        return "is approved: build it.", btn("build", "Build", b, True)
    note = f'<a class="btn" href="/doc/{w["build"]}">Build note</a> '
    rd = lambda r: (ROOT / r).read_text(encoding="utf-8") if r else None
    plan = audit_plan(rd(b) or "", rd(w["build"]), rd(w["audit"]))
    prog = build_progress(b, w["build"], w["audit"])
    audit_link = audit_buttons(w)
    if plan["next"]:
        k, n, built = plan["next"], plan["n"], plan["built"]
        verb = "Resume" if resuming(rd(w["build"])) else "Continue"
        cont = btn("build", f"Skip audit: part {k} of {n}" if plan["pending"] else f"{verb}: part {k} of {n}", b, not plan["pending"])
        if plan["pending"]:
            return (f"has built part {built}: the brief plans an audit here, before part {k}.{prog}",
                    note + btn("audit", f"Audit up to part {built}", b, True) + " " + cont)
        if plan["fix"]:
            return (f"is audited up to part {built}: comment on the audit which findings to fix, then Fix; Continue then builds part {k}.{prog}",
                    note + audit_link + btn("fix", "Fix", b, True) + " " + btn("build", f"{verb}: part {k} of {n}", b))
        if verb == "Resume":
            return f"is being built: part {k} of {n} is half done; Resume finishes it in a fresh session.{prog}", note + cont
        return f"is being built: part {k} of {n} next.{prog}", note + btn("audit", "Audit now", b) + " " + cont
    if plan["pending"]:
        return f"is built: audit it.{prog}", note + btn("audit", "Audit", b, True)
    if not w["spec"]:
        if plan["fix"]:
            return ("is audited: comment on the audit which findings to fix, then Fix; then update the spec.",
                    audit_buttons(w) + btn("fix", "Fix", b, True) + " " + btn("spec", "Update spec", b))
        return "is audited and fixed: update the spec.", audit_buttons(w) + btn("spec", "Update spec", b, True)
    return None


def todo(doc, ws):
    cards = doc["decisions"]
    by_id = {d["id"]: d for d in cards}
    ids = lambda ds: " ".join(cid(d["id"], by_id) for d in ds)
    drafts = [d for d in cards if d.get("status") == "draft"]
    kept, fresh = [d for d in drafts if d.get("kept")], [d for d in drafts if not d.get("kept")]
    opened = [d for d in cards if d.get("status", "open") == "open"]
    board = '<a class="btn primary" href="#decisions">Open the board</a>'
    real = [s for s in stages(doc) if s[0] != later_heading(doc)]
    out = []
    if not real:
        out.append(("No stages yet: frame the project, then scope the first stage. Frame asks what it is for, cuts it into "
                    "stages, sketches SPEC and puts the first foundational questions on the board.",
                    btn("frame", "Frame the project", "", True)))
    if INBOX.exists():
        out.append((f"Your marks from the board ({ago(INBOX.stat().st_mtime)}) wait to be recorded.",
                    btn("record", "Record them", primary=True) + f' <a class="btn" href="/doc/{rel(INBOX)}">Read</a>'))
    if fresh:
        out.append((f"{len(fresh)} proposed question(s) to keep or drop: {ids(fresh)}", board))
    if kept:
        out.append((f"{len(kept)} kept question(s) to research: {ids(kept)}", btn("research", "Research them", " ".join(d["id"] for d in kept), True)))
    if opened:
        out.append((f"{len(opened)} choice(s) wait for you: {ids(opened)}", board))
    for w in ws:
        if (nx := next_step(w)):
            out.append((f"<b>{e(w['title'])}</b> {nx[0]}", nx[1]))
    if not out and real and all(d for _, items in real for d, _ in items):
        out.append(("Every stage is done. Frame the next one: what it is for, its items, its first questions.",
                    btn("frame", "Frame a stage", "", True)))
    if not out:
        out.append(("Nothing waits on you. Scope the next area below.", ""))
    return "".join(f'<div class="todo"><div class="todo-text">{t}</div><div>{b}</div></div>' for t, b in out)


def launch_panel(doc, ws):
    decided = [d for d in doc["decisions"] if d.get("status") == "decided"]
    briefed = {i for w in ws for i in w["ids"]}
    loose = sum(d["id"] not in briefed for d in decided)
    framed = any(s[0] != later_heading(doc) for s in stages(doc))
    rows = [btn("frame", "Frame", "", not framed) + '<input id="arg-frame" placeholder="Empty for the whole project, or a stage to add or re-cut">'
            '<span class="hint">purpose, stages, a SPEC skeleton, the foundational questions</span>',
            btn("scope", "Scope", "", framed) + '<input id="arg-scope" placeholder="Area to find open questions in"><span class="hint">questions that block building, as draft cards</span>',
            btn("research", "Research") + '<input id="arg-research" placeholder="Card ids, e.g. A1 A3"><span class="hint">options, evidence, a recommendation, a challenge</span>',
            btn("record", "Record") + '<span class="hint">applies what you sent from the board</span><span></span>',
            btn("design", "Design") + f'<input id="arg-design" placeholder="Card ids, or empty for decided cards not in a brief"><span class="hint">the software plan; {loose} decided card(s) not in a brief</span>']
    for action, label, opts, hint in [("brief", "Brief", [w["design"] for w in ws if w["design"] and not w["brief"]], "the page you read and approve"),
                                      ("build", "Build", [w["brief"] for w in ws if w["approved"]], "builds an approved brief; again after the audit to fix"),
                                      ("audit", "Audit", [w["brief"] for w in ws if w["build"]], "independent check against brief and design"),
                                      ("spec", "Spec", [w["brief"] for w in ws if w["audit"]], "the spec describes what was built")]:
        if opts:
            sel = "".join(f'<option value="{e(p)}">{e(Path(p).stem)}</option>' for p in opts)
            rows.append(btn(action, label) + f'<select id="arg-{action}">{sel}</select><span class="hint">{hint}</span>')
        else:
            rows.append(f'<button type="button" class="btn" disabled>{label}</button><span class="hint">nothing ready for this step</span><span class="hint">{hint}</span>')
    rows.append(btn("free", "Open") + '<input id="arg-free" placeholder="Anything else: a question, a fix, something to explain"><span class="hint">a plain session</span>')
    return "\n".join(rows)


def build_chip(w):
    """The build step is done only when every part is built; before that it says how far."""
    if not w["build"]:
        return '<span class="chip">build</span>'
    note = (ROOT / w["build"]).read_text(encoding="utf-8")
    n = max((k for k, _ in parts((ROOT / w["brief"]).read_text(encoding="utf-8"))), default=1)
    nxt = next_part(note)
    if nxt is None or nxt > n:
        return f'<a class="chip ok" href="/doc/{w["build"]}">build</a>'
    return f'<a class="chip" href="/doc/{w["build"]}">build {nxt - 1}/{n}</a>'


def work_html(ws, by_id):
    rows = []
    for w in ws:
        chip = lambda label, path, done=True: (f'<a class="chip ok" href="/doc/{path}">{label}</a>' if path and done else f'<span class="chip">{label}</span>')
        steps = " ".join([chip("design", w["design"]), chip("brief", w["brief"]), chip("approved", w["brief"], bool(w["approved"])),
                          build_chip(w), chip("audit", w["audit"]), chip("spec", w["brief"], bool(w["spec"]))])
        nx = next_step(w)
        cards = " ".join(cid(i, by_id) for i in w["ids"] if i in by_id)
        rows.append(f'<tr><td><a href="/doc/{w["brief"] or w["design"]}">{e(w["title"])}</a><br>{cards}</td><td>{steps}</td>'
                    f'<td class="r">{nx[1] if nx else "<span class=chip>done</span>"}</td></tr>')
    return "".join(rows) or '<tr><td colspan="3">Nothing in flight. Work starts with Design once cards are decided.</td></tr>'


def stage_states(section, items):
    """Item states for a README section from the brief being built for it (its title starts with the section's name
    before ':'): closed, audited, built or ''."""
    key = section.split(":")[0].strip()
    for w in work():
        if key and w["brief"] and w["build"] and w["title"].startswith(key):
            rd = lambda r: (ROOT / r).read_text(encoding="utf-8") if r else None
            return item_states(rd(w["brief"]) or "", rd(w["build"]), rd(w["audit"]), items)
    return ["closed" if d else "" for d, _ in items]


def progress(doc):
    out, opened = [], False
    for title, items in stages(doc):
        n, total = sum(d for d, _ in items), len(items)
        show = not opened and n < total and title != later_heading(doc)
        opened = opened or show
        states = stage_states(title, items)
        lab = {"audited": " (built, audited)", "built": " (built, not yet audited)"}
        lis = "".join(f'<li class="{"done" if s == "closed" else s}">{e(x)}<span class="hint">{lab.get(s, "")}</span></li>'
                      for (_, x), s in zip(items, states))
        na, nb = states.count("audited"), states.count("built")
        segs = "".join(f'<i class="{c}" style="width:{100 * k / total:.0f}%"></i>' for c, k in (("", n), ("audited", na), ("built", nb)) if k)
        extra = " &middot; ".join(x for x in (f"{na} audited" if na else "", f"{nb} built, not yet audited" if nb else "") if x)
        out.append(f'<div class="panel"><h3><span>{e(title)}</span><span class="chip{" ok" if n == total else ""}">{f"{n + na + nb} of {total} built" if na + nb else f"{n} of {total}"}</span></h3>'
                   f'<div class="meter stack">{segs}</div>'
                   + (f'<div class="pmeta">{extra}; an item is ticked when its work closes (/spec).</div>' if extra else "")
                   + f'<details{" open" if show else ""}><summary>Items</summary><ul class="items">{lis}</ul></details></div>')
    return "".join(out) or '<p class="hint">No stages yet. Frame writes them as <code>### Stage</code> sections with <code>- [ ]</code> items in README.md, and they show here.</p>'


def housekeeping(doc):
    """Counts that should stay flat or shrink between pieces of work; growth is work piling up."""
    later = next((items for t, items in stages(doc) if t == later_heading(doc)), [])
    # git lists tracked + untracked-not-ignored files without walking .venv, data caches or node_modules
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    tests = [f for f in files if re.match(r"(test_.*|.*_test|.*\.(test|spec))\.\w+$", Path(f).name) and (ROOT / f).exists()]
    count = lambda d, g: len(list((ROOT / d).glob(g))) if (ROOT / d).exists() else 0
    return (f'<p class="hint">{len(tests)} test files · {sum(not d for d, _ in later)} open on the {e(later_heading(doc))} list · '
            f'{count("docs/notes", "*.md")} notes · {count("experiments", "*")} experiments '
            f'<span title="These should stay flat or shrink between pieces of work. Growth is work piling up.">ⓘ</span></p>')


def dashboard() -> str:
    doc = load()
    cards, ws, g = doc["decisions"], work(), git()
    by_id = {d["id"]: d for d in cards}
    n = {k: sum(d.get("status", "open") == k for d in cards) for k in ("draft", "open", "decided")}
    pages = sorted((ROOT / "reports").glob("*.html"), key=lambda p: -p.stat().st_mtime)
    docs = [ROOT / "README.md", ROOT / "SPEC.md", ROOT / "CLAUDE.md", *sorted(DOCS.glob("*.md")), *sorted((DOCS / "notes").glob("*.md"), reverse=True)]
    row = lambda href, label, t: f'<tr><td><a href="{href}">{e(label)}</a></td><td class="r">{ago(t)}</td></tr>'
    prow = "".join(row(f"/{p.name}", p.stem.replace("_", " "), p.stat().st_mtime) for p in pages)
    drow = "".join(row(f"/doc/{rel(p)}", rel(p), p.stat().st_mtime) for p in docs if p.exists())
    board_body, board_js = board(doc)
    pages_panel = f'<div class="panel"><h3>Pages</h3><table>{prow}</table></div>' if prow else ""
    body = f"""<main>
<header class="top"><h1>{e(doc["board"].get("project", ROOT.name))}</h1>
<div class="bar"><span>Branch <b>{e(g["branch"])}</b></span><span><b>{g["dirty"]}</b> uncommitted files</span><span>Last commit {e(g["last"])}</span></div>
<nav class="tabs"><a href="#overview" data-tabfor="overview">Overview</a><a href="#decisions" data-tabfor="decisions">Decisions <span class="chip">{n["draft"] + n["open"]} open</span></a></nav></header>
<div data-tab="overview">
<section><h2>What waits on you</h2><div class="next">{todo(doc, ws)}</div></section>
<section><h2>Start a session</h2><p class="sec-lede">Each button opens a terminal with Claude in this repo, already working on that step.</p>
<div class="panel launch">{launch_panel(doc, ws)}</div></section>
<section><h2>Work in flight</h2><p class="sec-lede">Design, brief (you approve), build, audit, spec. Each step's file opens from its chip.</p>
<div class="panel"><table><tr><th>Work</th><th>Steps</th><th></th></tr>{work_html(ws, by_id)}</table>{housekeeping(doc)}</div></section>
<section><h2>Progress</h2><div class="grid">{progress(doc)}</div></section>
<section><div class="grid">{pages_panel}<div class="panel"><h3>Documents</h3><table>{drow}</table></div></div></section>
</div>
<div data-tab="decisions" hidden>{board_body}</div>
</main><div id="toast" role="status"></div>"""
    return page("Dashboard", body, board_js + DASH_JS + KATEX_JS)

# ---------------------------------------------------------------- the decisions board

def card(d, blocks):
    did, judg = d["id"], d.get("stakes", "judgment") == "judgment"
    opts = []
    for o in d["options"]:
        rec = o["key"] == d["rec"]
        opts.append(f'<label class="opt{" rec" if rec else ""}"><input type="radio" name="{did}" value="{e(o["key"])}"><span class="opt-body">'
                    f'<span class="opt-head"><span class="opt-key">{e(o["key"])}</span> {o["label"]} {"<span class=rec-badge>Recommended</span>" if rec else ""}</span>'
                    f'<span class="opt-what">{o.get("what", "")}</span>'
                    + (f'<span class="opt-leads"><span class="arrow">→</span> {o["leads_to"]}</span>' if o.get("leads_to") else "") + "</span></label>")
    ctx = "".join(f"<li>{c}</li>" for c in d.get("context", []))
    caps = d.get("fig_caps", [])
    figs = "".join(f'<figure class="fig">{f"<figcaption><span>{c}</span></figcaption>" if (c := caps[i] if i < len(caps) else "") else ""}{fig(p)}</figure>'
                   for i, p in enumerate(d.get("figs", [])))
    chal = "".join(f"<li>{c}</li>" for c in d.get("challenge", []))
    chal = f'<div class="challenge"><p><b>Independent challenge.</b> A reviewer that did not write this card argues against it:</p><ul>{chal}</ul></div>' if chal else ""
    rel_ = " ".join(f'<a class="chip" href="#{x}">{x}</a>' for x in d.get("depends", []))
    feeds = " ".join(f'<a class="chip" href="#{x}">{x}</a>' for x in blocks.get(did, []))
    rel_ = f'<p class="rel">{f"<span>Depends on {rel_}</span>" if rel_ else ""}{f"<span>Feeds {feeds}</span>" if feeds else ""}</p>' if rel_ or feeds else ""
    links = "".join(f'<a href="{e(u)}">{e(t)}</a>' for t, u in d.get("links", []))
    text = f"""<div class="dec-text"><p class="why"><b>Why it matters.</b> {d.get("why", "")}</p>{f'<ul class="ctx">{ctx}</ul>' if ctx else ""}
<fieldset class="opts-set"><legend>Options</legend>{"".join(opts)}</fieldset>
<p class="rec-why"><b>Recommendation: {e(d["rec"])}.</b> {d.get("rec_why", "")}</p>{chal}
<label class="note-l">Your note <textarea data-note="{did}" rows="2" placeholder="Optional: a condition, a doubt, a question"></textarea></label>{rel_}{f'<p class="links">Read more: {links}</p>' if links else ""}</div>"""
    if figs:
        text = f'<div class="dec-grid">{text}<div class="dec-figs">{figs}</div></div>'
    stakes = '<span class="stakes judg">Needs your judgment</span>' if judg else '<span class="stakes dflt">Default is fine unless you disagree</span>'
    head = (f'<div class="dec-head"><span class="dec-id">{did}</span><h3>{d["title"]}</h3>{stakes}<span class="state" data-state="{did}">Open</span></div>'
            f'<p class="question">{d["question"]}</p>')
    if judg:
        return f'<article class="dec judgment" id="{did}" data-id="{did}" data-stakes="judgment">{head}{text}</article>'
    rec_label = next(o["label"] for o in d["options"] if o["key"] == d["rec"])
    return (f'<details class="dec default" id="{did}" data-id="{did}" data-stakes="default"><summary>{head}'
            f'<p class="dflt-pick">Recommended: <b>{e(d["rec"])}</b>, {rec_label}</p></summary>{text}</details>')


def draft(d):
    did = d["id"]
    opt = lambda k, head, what: (f'<label class="opt"><input type="radio" name="{did}" value="{k}"><span class="opt-body">'
                                 f'<span class="opt-head">{head}</span><span class="opt-what">{what}</span></span></label>')
    why = f'<p class="why"><b>Why ask.</b> {d["why"]}</p>' if d.get("why") else ""
    return (f'<article class="dec draft" id="{did}" data-id="{did}" data-stakes="draft"><div class="dec-head"><span class="dec-id">{did}</span>'
            f'<h3>{d["title"]}</h3><span class="stakes drafttag">Proposed question</span><span class="state" data-state="{did}">Open</span></div>'
            f'<p class="question">{d["question"]}</p>{why}<fieldset class="opts-set draft-opts"><legend>Research this?</legend>'
            f'{opt("keep", "Keep", "Work out the options and a recommendation.")}{opt("drop", "Drop", "Not needed, settled, or a default is fine.")}</fieldset>'
            f'<label class="note-l">Your note <textarea data-note="{did}" rows="2" placeholder="Reword it, merge it, or say what you want to know"></textarea></label></article>')


def board(doc):
    cards, b = doc["decisions"], doc["board"]
    drafts = [d for d in cards if d.get("status") == "draft"]
    opened = [d for d in cards if d.get("status", "open") == "open"]
    done = [d for d in cards if d.get("status") == "decided"]
    blocks = {}
    for d in cards:
        for x in d.get("depends", []):
            blocks.setdefault(x, []).append(d["id"])
    meta = {d["id"]: dict(title=plain(d["title"]), rec=d["rec"], stakes=d.get("stakes", "judgment"), rev=d.get("rev", 1),
                          labels={o["key"]: plain(o["label"]) for o in d["options"]}) for d in opened}
    meta.update({d["id"]: dict(title=plain(d["title"]), rec="keep", stakes="draft", rev=d.get("rev", 1), draft=True,
                               labels={"keep": "keep", "drop": "drop"}) for d in drafts})
    secs = []
    if drafts:
        secs.append('<section id="g-drafts"><h2>Proposed questions</h2><p class="sec-lede">What a session thinks must be decided before this can be built. '
                    'Keep, drop or reword each; add what is missing. Only kept questions get researched.</p>'
                    '<div class="dflt-bar"><button type="button" class="btn" data-accept-sel=".dec.draft">Keep all not yet marked</button></div>'
                    + "".join(draft(d) for d in drafts)
                    + '<label class="note-l new-q">Questions to add <textarea data-note="_new" rows="3" placeholder="One per line"></textarea></label></section>')
    groups = doc["groups"] or [dict(id=None, title="Open choices", lede="")]
    for g in groups:
        ds = [d for d in opened if g["id"] is None or d.get("group") == g["id"]]
        if not ds:
            continue
        j = "".join(card(d, blocks) for d in ds if d.get("stakes", "judgment") == "judgment")
        dd = [d for d in ds if d.get("stakes") == "default"]
        dflt = (f'<div class="dflt-block"><div class="dflt-bar"><h3>Defaults ({len(dd)})</h3><p>Standard choices with little at stake. Open one to see the reasoning, or accept them together.</p>'
                f'<button type="button" class="btn" data-accept-group>Accept these {len(dd)} recommendations</button></div>' + "".join(card(d, blocks) for d in dd) + "</div>") if dd else ""
        secs.append(f'<section id="g-{g["id"]}"><h2>{g["title"]}</h2><p class="sec-lede">{g.get("lede", "")}</p>{j}{dflt}</section>')
    if done:
        items = "".join(f'<li id="{d["id"]}"><b>{d["id"]}</b> {d["title"]}: {e(str(d.get("choice", "")))}</li>' for d in done)
        secs.append(f'<section id="decided"><h2>Decided</h2><ul>{items}</ul></section>')
    lede = b.get("lede", "") or ("Nothing open: press Scope on the Overview tab." if not (drafts or opened) else "")
    body = f"""<header class="board-top"><p class="lede"><b>{e(b.get("title", "Decisions"))}.</b> {lede} Mark each card, add notes, then press Send.</p></header>
<div class="toolbar"><div class="progress"><span id="prog-text"></span><span class="bar"><span id="prog-bar"></span></span></div>
<div class="filters"><button type="button" class="btn f on" data-filter="all">All</button><button type="button" class="btn f" data-filter="judgment">Needs judgment</button><button type="button" class="btn f" data-filter="open">Not chosen yet</button></div>
<div class="actions"><button type="button" class="btn primary" id="export">Send</button><button type="button" class="btn" id="reset">Clear</button></div></div>
{"".join(secs)}
<dialog id="exp-dlg"><h2>Your choices</h2><p id="exp-msg"></p><textarea id="exp-txt" rows="14" readonly></textarea><form method="dialog"><button class="btn primary">Close</button></form></dialog>"""
    key = "workbench-" + re.sub(r"\W", "-", str(ROOT))
    js = f"<script>const META = {json.dumps(meta)}, BOARD = {json.dumps(b.get('title', 'Decisions'))}, KEY = {json.dumps(key)};\n{(HERE / 'decisions.js').read_text(encoding='utf-8')}</script>"
    return body, js

# ---------------------------------------------------------------- pages and scripts

FONTS = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400;500;600;700&display=swap">'
         '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">')


def page(title, body, scripts=""):
    css = (HERE / "style.css").read_text(encoding="utf-8")
    extra = load()["board"].get("css")                  # optional: the project's CSS for its inline SVG figures
    if extra and (ROOT / extra).is_file():
        css += (ROOT / extra).read_text(encoding="utf-8")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)}</title>{FONTS}<style>{css}</style></head><body>{body}{scripts}</body></html>')


DASH_JS = r"""<script>
const toast = m => { const t = document.getElementById("toast"); t.textContent = m; t.classList.add("on"); setTimeout(() => t.classList.remove("on"), 7000); };
const post = async (url, body) => { const r = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}); return [r.ok, await r.text()]; };
document.querySelectorAll("[data-launch]").forEach(b => b.addEventListener("click", async () => {
  const a = b.dataset.launch, inp = document.getElementById("arg-" + a), arg = b.dataset.arg || (inp ? inp.value.trim() : "");
  if ((a === "scope" || a === "research") && !arg) { inp.focus(); toast(a === "scope" ? "Type the area to scope first." : "Type the card ids first."); return; }
  const [ok, msg] = await post("/launch", {action: a, arg}); toast(ok ? msg : "Could not launch: " + msg);
}));
document.querySelectorAll("[data-approve]").forEach(b => b.addEventListener("click", async () => {
  if (!confirm("Approve this brief? A build session can then start from it.")) return;
  const [ok, msg] = await post("/approve", {path: b.dataset.approve}); toast(ok ? "Approved." : msg);
}));
function route() {
  let t = decodeURIComponent(location.hash.slice(1) || "overview");
  const el = document.getElementById(t), home = !document.querySelector('[data-tab="' + t + '"]') && el && el.closest("[data-tab]");
  if (home) { t = home.dataset.tab; if (el.tagName === "DETAILS") el.open = true; requestAnimationFrame(() => el.scrollIntoView()); }
  else if (!document.querySelector('[data-tab="' + t + '"]')) t = "overview";
  document.querySelectorAll("[data-tab]").forEach(x => { x.hidden = x.dataset.tab !== t; });
  document.querySelectorAll("[data-tabfor]").forEach(a => a.classList.toggle("on", a.dataset.tabfor === t));
}
addEventListener("hashchange", route); route();
let key, stale = false;
const busy = () => document.querySelector("dialog[open]") || /^(TEXTAREA|INPUT|SELECT)$/.test((document.activeElement || {}).tagName || "");
setInterval(async () => {
  try { const k = await (await fetch("/state", {cache: "no-store"})).text(); if (key && k !== key) stale = true; key = k; } catch (e) {}
  if (stale && !busy()) { sessionStorage.setItem("wb-y", scrollY); location.reload(); }
}, 2000);
const ago = s => s == null ? "" : s < 60 ? s + "s ago" : Math.round(s / 60) + " min ago";
async function live() {
  for (const el of document.querySelectorAll(".live")) {
    try {
      const d = await (await fetch("/pulse?b=" + encodeURIComponent(el.dataset.brief) + "&a=" + el.dataset.action, {cache: "no-store"})).json();
      const w = el.querySelector(".l-what");
      w.textContent = d.said ? d.said : d.what ? d.what.split(": ").slice(1).join(": ").slice(0, 70) : "waiting for its first step";
      w.title = d.what;
      el.querySelector(".l-bar i").style.width = (d.total ? 100 * d.done / d.total : 0) + "%";
      el.querySelector(".l-n").textContent = d.total ? d.title.split(":")[0] + ": " + d.done + "/" + d.total + " ticked" : d.title;
      el.querySelector(".l-last").textContent = [d.since != null ? ago(d.since) : "", d.tests ? "tests: " + d.tests + (d.tests_since != null ? " (" + ago(d.tests_since) + ")" : "") : ""].filter(Boolean).join(" · ");
      el.classList.toggle("active", d.since != null && d.since < 60);   // blink only while it is running steps
      el.classList.toggle("idle", d.since != null && d.since > 300);
      el.dataset.due = Date.now() + d.next_in * 1000; tick();
    } catch (e) { el.querySelector(".l-last").textContent = "dashboard cannot reach its server"; }
  }
}
function tick() {
  const now = Date.now();
  for (const el of document.querySelectorAll(".live")) {
    const s = Math.round((+el.dataset.due - now) / 1000), n = el.querySelector(".l-next");
    if (isNaN(s)) continue;
    n.textContent = s > 0 ? "note update due in " + Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") : "note update due at its next step";
  }
}
live(); setInterval(live, 3000); setInterval(tick, 1000);
if (sessionStorage.getItem("wb-y")) { scrollTo(0, +sessionStorage.getItem("wb-y")); sessionStorage.removeItem("wb-y"); }
</script>"""

KATEX_JS = r"""<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"
  onload="renderMathInElement(document.querySelector('[data-tab=decisions]'), {delimiters: [{left: '\\[', right: '\\]', display: true}, {left: '\\(', right: '\\)', display: false}], throwOnError: false})"></script>"""

DOC_JS = r"""<script src="https://cdn.jsdelivr.net/npm/marked@14/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>
<script>
const raw = document.getElementById("src").textContent, keep = [];
// keep TeX away from markdown: $$..$$, \[..\], \(..\), $..$ (no space just inside the dollars, so prices stay text)
const prot = raw.replace(/\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?=\S)[^$\n]+?(?<=\S)\$/g, m => "@@TEX" + (keep.push(m) - 1) + "@@");
const el = document.getElementById("doc");
el.innerHTML = marked.parse(prot).replace(/@@TEX(\d+)@@/g, (_, i) => keep[+i].replace(/&/g, "&amp;").replace(/</g, "&lt;"));
const h1 = el.querySelector("h1"); if (h1) document.title = h1.textContent;
renderMathInElement(el, {delimiters: [{left: "$$", right: "$$", display: true}, {left: "\\[", right: "\\]", display: true},
  {left: "\\(", right: "\\)", display: false}, {left: "$", right: "$", display: false}], throwOnError: false});
// card ids link to the board; long pages get a table of contents; mermaid blocks become diagrams
const known = new Set(CARD_IDS), walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {acceptNode: n =>
  n.parentElement.closest("code,pre,a,h1,.katex") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT});
const texts = []; while (walk.nextNode()) texts.push(walk.currentNode);
for (const n of texts) {
  if (!/\b[A-Z]\d{1,2}\b/.test(n.data)) continue;
  const span = document.createElement("span");
  span.innerHTML = n.data.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/(?<![§\w.])([A-Z]\d{1,2})\b/g, (m, id) => known.has(id) ? '<a class="cid" href="/#' + id + '">' + id + "</a>" : m);
  n.replaceWith(...span.childNodes);
}
const h2s = [...el.querySelectorAll("h2")];
if (h2s.length >= 4) {
  const nav = document.createElement("nav"); nav.className = "toc"; nav.innerHTML = "<b>On this page</b>";
  h2s.forEach((h, i) => { h.id ||= "s" + i; const a = document.createElement("a"); a.href = "#" + h.id; a.textContent = h.textContent; nav.append(a); });
  (h1 || el.firstChild).after(nav);
}
const mm = el.querySelectorAll("pre code.language-mermaid");
if (mm.length) import("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs").then(({default: m}) => {
  mm.forEach(c => { const d = document.createElement("div"); d.className = "mermaid"; d.textContent = c.textContent; c.parentElement.replaceWith(d); });
  m.initialize({startOnLoad: false, theme: matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "neutral"}); m.run();
});
el.querySelectorAll("a[href]").forEach(a => { const h = a.getAttribute("href"); if (/\.md(#.*)?$/.test(h) && !/^[a-z]+:/.test(h)) a.href = new URL(h, location.href).pathname; });
let t; setInterval(async () => { try { const m = (await fetch(location.pathname, {method: "HEAD", cache: "no-store"})).headers.get("Last-Modified"); if (t && m !== t) location.reload(); t = m; } catch (e) {} }, 1500);
</script>"""


def doc_page(path: Path) -> str:
    src = path.read_text(encoding="utf-8").replace("</script", "<\\/script")
    ids = json.dumps([d["id"] for d in load()["decisions"]])
    body = (f'<main><div class="crumbs"><a href="/">Dashboard</a><span>{e(rel(path))}</span><span>updated {ago(path.stat().st_mtime)}</span></div>'
            f'<article class="doc" id="doc"></article>{comment_box(path)}</main><script id="src" type="text/plain">{src}</script><script>const CARD_IDS = {ids};</script>')
    return page(path.name, body, DOC_JS)


def comment_box(path: Path) -> str:
    """Under a brief: ask a question or ask for a change. Saved to the brief's thread in .workbench/comments/; "Save and get
    an answer" also opens a session (/workbench:revise) that replies in the thread and edits the brief."""
    audit = path.parent.resolve() == STEPS["audits"].resolve()
    if not audit and path.parent.resolve() != STEPS["briefs"].resolve():
        return ""
    brief, kind = (STEPS["briefs"] / path.name, "audit") if audit else (path, "")
    f, st = comments_file(brief, kind), comment_state(brief, kind)
    thread = (f'<a href="/doc/{rel(f)}">Earlier comments and replies</a>'
              + (" (one waits for an answer)" if st == "open" else "")) if f.exists() else "No comments yet."
    return f"""<section class="comment-box" id="comment"><h2>Comment or ask</h2>
<p class="hint">{"Which findings to fix or accept, a question, or a disagreement with a finding." if audit else "A question about the brief, or a change you want."} {thread}</p>
<textarea id="c-text" rows="6" placeholder="{"Fix the medium ones and the second low one; accept the first low one as a deviation; skip the rest. Or ask why a finding matters." if audit else "A question (why is this fixed?) or a change (split part 4 into two sessions)."}"></textarea>
<p><button type="button" class="btn primary" id="c-answer">Save and get an answer</button> <button type="button" class="btn" id="c-save">Save only</button></p>
<div id="toast" role="status"></div></section>
<script>(() => {{
  const t = document.getElementById("c-text"), path = {json.dumps(rel(path))};
  const toast = (m) => {{ const x = document.getElementById("toast"); x.textContent = m; x.classList.add("on"); setTimeout(() => x.classList.remove("on"), 7000); }};
  const post = async (u, b) => {{ const r = await fetch(u, {{method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify(b)}}); return [r.ok, await r.text()]; }};
  const save = async (answer) => {{
    if (!t.value.trim()) {{ t.focus(); return toast("Write the comment first."); }}
    let [ok, msg] = await post("/comment", {{path, text: t.value}});
    if (!ok) return toast(msg);
    t.value = "";
    if (!answer) return toast("Saved. Answer comments on the dashboard when you are done.");
    [ok, msg] = await post("/launch", {{action: {json.dumps("revise-audit" if audit else "revise")}, arg: {json.dumps(rel(brief))}}});
    toast(ok ? msg : "Saved, but could not launch: " + msg);
  }};
  document.getElementById("c-answer").addEventListener("click", () => save(true));
  document.getElementById("c-save").addEventListener("click", () => save(false));
}})()</script>"""

# ---------------------------------------------------------------- actions

# The model each step runs on is its skill's `model:` frontmatter (skills/<step>/SKILL.md), so it is set in one place.
# Judgment the user relies on (research, design, the auditor agent) runs on Opus; work against a decided card or an
# approved brief runs on Sonnet; each check runs on the other model than the work it checks.
def model(action: str) -> str | None:
    p = HERE.parent / "skills" / ("build" if action == "fix" else action.split("-")[0]) / "SKILL.md"
    m = re.search(r"^model: *(\S+)", p.read_text(encoding="utf-8"), re.M) if p.exists() else None
    return m[1] if m else None


PROMPTS = {"frame": "/workbench:frame {a}", "scope": "/workbench:scope {a}", "research": "/workbench:research {a}", "record": "/workbench:record",
           "design": "/workbench:design {a}", "brief": "/workbench:brief {a}", "revise": "/workbench:revise {a}", "revise-audit": "/workbench:revise audit {a}", "build": "/workbench:build {a}", "fix": "/workbench:build {a} fix",
           "audit": "/workbench:audit {a}", "spec": "/workbench:spec {a}", "free": "{a}"}


def launch(action: str, arg: str) -> str:
    """Open a terminal running claude with this step's prompt. Without a known terminal, return the command to paste."""
    if action not in PROMPTS or not SAFE_ARG.fullmatch(arg):
        raise ValueError("unknown action, or characters not allowed in the text")
    if action in ("build", "fix", "audit", "spec", "revise", "revise-audit") and not is_brief(arg):
        raise ValueError("not a brief in docs/briefs")
    if action in ("scope", "research") and not arg:
        raise ValueError("needs an area or card ids")
    if action in ("build", "fix") and (t := running("build", arg) or running("fix", arg)):
        raise ValueError(f"a build session on this brief is already running (since {t})")
    prompt = PROMPTS[action].format(a=arg).strip()
    part_model = None
    if action == "build":                           # name the part, so the session knows where it starts
        note = STEPS["builds"] / Path(arg).name
        n = max((k for k, _ in parts((ROOT / arg).read_text(encoding="utf-8"))), default=1)
        k = next_part(note.read_text(encoding="utf-8")) if note.exists() else 1
        prompt += f" part {k} of {n}" if k else ""
        part_model = part_line((ROOT / arg).read_text(encoding="utf-8"), k or 1, "Model")
    exports = 'export PATH="$HOME/.local/bin:$PATH"\n' + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in ENV.items())
    model_ = f"--model {m} " if (m := part_model if part_model in ("opus", "sonnet") else model(action)) else ""
    cmd = f"claude {model_}{shlex.quote(prompt)}" if prompt else "claude"
    STATE.mkdir(exist_ok=True)
    for old in STATE.glob("launch-*"):              # a week old: no session, or relaunch loop, still reads it
        if time.time() - old.stat().st_mtime > 7 * 86400:
            old.unlink(missing_ok=True)
    script = STATE / f"launch-{action}-{datetime.now():%Y%m%d-%H%M%S}.sh"   # one per launch: two quick clicks never share one
    # A session on a brief leaves a marker while claude runs, so the dashboard shows it instead of a Start button.
    mark = shlex.quote(str(STATE / "running" / f"{action}--{Path(arg).name}")) if action in ("build", "fix", "audit", "spec", "revise", "revise-audit") else ""
    pre = f'mkdir -p "$(dirname {mark})"; echo "$$ $(date +%H:%M)" > {mark}\n' if mark else ""
    if action in ("build", "fix"):                  # the hook that records each step and asks for the note when it goes stale
        pulse_py = f"python3 {shlex.quote(str(HERE / 'build_pulse.py'))}"
        hook = {"hooks": {"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": pulse_py, "timeout": 10}]}],
                          "Stop": [{"hooks": [{"type": "command", "command": pulse_py + " --stop", "timeout": 10}]}]}}
        script.with_suffix(".json").write_text(json.dumps(hook), encoding="utf-8")
        name = Path(arg).name
        pre += (f"export WORKBENCH_NOTE={shlex.quote(str(STEPS['builds'] / name))}\n"
                f"export WORKBENCH_PULSE={shlex.quote(str(STATE / 'pulse' / (name + '.json')))}\n")
        cmd = cmd.replace("claude ", f"claude --settings {shlex.quote(str(script.with_suffix('.json')))} ", 1)
        if action == "build":                       # a context handoff (build_pulse.py) flags a relaunch: a fresh session on the same part
            flag = shlex.quote(str(STATE / "relaunch" / name))
            pre += f"export WORKBENCH_RELAUNCH={flag}\n"
            cmd = (f"for n in 1 2 3 4 5 6; do\n  rm -f {flag}\n  {cmd}\n  [ -f {flag} ] || break\n"
                   f"  echo; echo \"Context handoff: starting a fresh session on the same part ($n)\"; sleep 3\ndone\nrm -f {flag}")
    post = f"rm -f {mark}\n" if mark else ""
    script.write_text(f"#!/bin/bash\ncd {shlex.quote(str(ROOT))}\n{exports}{pre}{cmd}\n{post}exec bash -l\n", encoding="utf-8")
    script.chmod(0o755)
    if (wt := shutil.which("wt.exe")):                       # WSL: a new Windows Terminal tab
        subprocess.Popen([wt, "-w", "0", "nt", "--title", f"{ROOT.name} {action}", "wsl.exe",
                          *(["-d", d] if (d := os.environ.get("WSL_DISTRO_NAME")) else []), "--", "bash", "-l", str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "Terminal", str(script)])
    elif (term := shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")):
        subprocess.Popen([term, "--", "bash", "-l", str(script)])
    else:
        return f"No terminal found. Run: {cmd}"
    return f"Opened a terminal: {prompt or 'claude'}"


def is_brief(path: str) -> bool:
    p = (ROOT / path).resolve()
    return p.parent == STEPS["briefs"].resolve() and p.suffix == ".md" and p.exists()


def comment(path: str, text: str) -> None:
    """Append your comment or question on a brief to its thread; a /workbench:revise session answers below it."""
    text = text.strip()
    kind = "audit" if Path(path).parent.name == "audits" else ""   # one file name across design, brief, build, audit
    if kind:
        path = f"{rel(STEPS['briefs'])}/{Path(path).name}"
    if not is_brief(path):
        raise ValueError("not a brief in docs/briefs")
    if not text or len(text) > 20000:
        raise ValueError("empty comment" if not text else "comment too long")
    p = (ROOT / path).resolve()
    f = comments_file(p, kind)
    COMMENTS.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        doc = STEPS["audits"] / p.name if kind else p
        f.write_text(f"# Comments on {'the audit of ' if kind else ''}{p.name}\n\n{'Audit' if kind else 'Brief'}: [{rel(doc)}](/doc/{rel(doc)})\n", encoding="utf-8")
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(f"\n## Comment {datetime.now():%Y-%m-%d %H:%M}\n\n{text}\n")


def approve(path: str) -> None:
    if not is_brief(path):
        raise ValueError("not a brief in docs/briefs")
    p = ROOT / path
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    if any(re.match(r"Approved:", ln) for ln in lines):
        return
    i = next((k + 1 for k, ln in enumerate(lines) if ln.startswith("# ")), 0)
    lines.insert(i, f"\nApproved: {datetime.now():%Y-%m-%d}\n")
    p.write_text("".join(lines), encoding="utf-8")

# ---------------------------------------------------------------- check

def init() -> list[str]:
    """Create what the loop needs and is missing; never overwrite. Returns what was created."""
    made = []
    if not YAML.exists():
        DOCS.mkdir(exist_ok=True)
        YAML.write_text((HERE / "templates" / "decisions.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        made.append(rel(YAML))
    for d in [*STEPS.values(), DOCS / "notes"]:
        if not d.exists():
            d.mkdir(parents=True)
            (d / ".gitkeep").touch()
            made.append(rel(d) + "/")
    gi = ROOT / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    if ".workbench/" not in lines:
        gi.write_text("\n".join([*lines, ".workbench/"]) + "\n", encoding="utf-8")
        made.append(".gitignore: .workbench/")
    return made


def check() -> list[str]:
    """Decision docs agree: ids unique, references exist (bare card ids, 'decided A1, A2', 'decided A1–A6'), decided cards
    complete, superseded text gone, SPEC cites touches."""
    if not YAML.exists():
        return ["no docs/decisions.yaml: run workbench init"]
    doc, bad = load(), []
    cards = doc["decisions"]
    by_id = {c["id"]: c for c in cards}
    if len(by_id) != len(cards):
        bad.append("duplicate card ids")
    for c in cards:
        cid_, st = c.get("id", "?"), c.get("status", "open")
        if st not in ("draft", "open", "decided"):
            bad.append(f"{cid_}: unknown status {st}")
        if not (c.get("title") and c.get("question")):
            bad.append(f"{cid_}: needs a title and a question")
        if st != "draft" and not (c.get("options") and c.get("rec") in {o["key"] for o in c["options"]}):
            bad.append(f"{cid_}: needs options and a rec among them")
        if st == "decided" and not c.get("choice"):
            bad.append(f"{cid_}: decided without a choice")
        bad += [f"{cid_}: depends on unknown {d}" for d in c.get("depends", []) if d not in by_id]
    texts = {rel(p): p.read_text(encoding="utf-8") for p in [ROOT / "README.md", ROOT / "SPEC.md", *DOCS.glob("*.md")] if p.exists()}
    for c in cards:
        if c.get("status") != "decided":
            continue
        bad += [f"{n}: still says '{ph}' (superseded by {c['id']})" for ph in c.get("supersedes", []) for n, t in texts.items() if ph in t]
        spec = texts.get("SPEC.md", "")
        for sec in c.get("touches", []):
            m = re.search(rf"^#+ [^\n]*{re.escape(sec)}\b[^\n]*$(.*?)(?=^#+ |\Z)", spec, re.M | re.S)
            if not m or not re.search(rf"\b{c['id']}\b", m[1]):
                bad.append(f"SPEC {sec} does not cite {c['id']}")
    status = {c.get("id"): c.get("status", "open") for c in cards}
    for b in sorted(STEPS["briefs"].glob("*.md")):
        txt = b.read_text(encoding="utf-8")
        ks = {k for k, _ in parts(txt)} or {1}
        for ps, ids in card_table(txt):
            if not ids:
                bad.append(f"{rel(b)}: a 'Needs a card' row names no card (a choice without a card gets a draft card)")
            bad += [f"{rel(b)}: unknown card {i}" for i in ids if i not in by_id]
            bad += [f"{rel(b)}: no Part {k}" for k in ps if k not in ks]
        readme = (ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").exists() else ""
        bad += [f"{rel(b)}: part {k} delivers '{nm}', which starts no item of its README section, or more than one"
                for k, names in delivers(txt).items() for nm in names if match_item(nm, stage_items(readme, txt)) is None]
        note = STEPS["builds"] / b.name
        ticked = note_parts(note.read_text(encoding="utf-8")) if note.exists() else {}
        bad += [f"{rel(note)}: {x}" for x in (note_shape(note.read_text(encoding="utf-8")) if note.exists() else [])]
        bad += [f"{rel(note)}: part {k} has ticked statements but waits on {', '.join(ids)}"
                for k, ids in waiting(txt, status).items() if any(ticked.get(k, []))]
    letters = "".join(g["prefix"] for g in doc["groups"] if len(str(g.get("prefix", ""))) == 1)
    token = re.compile(rf"(?<![§\w.\-/#])[{letters}]\d{{1,2}}\b(?![.\-]\d)") if letters else None
    for n, t in texts.items():
        bad += [f"{n}: 'decided {i}' but {i} is not a decided card" for i in sorted(decided_refs(t))
                if by_id.get(i, {}).get("status") != "decided"]
        if token:   # a bare letter-and-number is a card (a SPEC section is written §3), and must exist
            bad += [f"{n}:{k}: no card {m[0]} (write a SPEC section as §3)" for k, l in enumerate(t.splitlines(), 1)
                    for m in token.finditer(l) if m[0] not in by_id]
    return bad


def decided_refs(text: str) -> set[str]:
    """Card ids in 'decided ...' references: 'decided R1', 'decided M1, M2', 'decided A1–A6'."""
    out = set()
    for m in re.finditer(r"decided ((?:[A-Z]\d+(?:[–-][A-Z]\d+)?(?:, )?)+)", text):
        for part in m[1].split(", "):
            a, _, b = part.partition("–") if "–" in part else part.partition("-")
            if b and a[0] == b[0]:
                out |= {f"{a[0]}{i}" for i in range(int(a[1:]), int(b[1:]) + 1)}
            elif a:
                out.add(a)
    return out

# ---------------------------------------------------------------- server

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def allowed(self) -> bool:
        ok = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in ok or (origin and origin.split("//")[-1] not in ok):
            self.send_error(403)
            return False
        return True

    def reply(self, body: bytes, ctype="text/html; charset=utf-8", mtime=None, code=200, head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if mtime:
            self.send_header("Last-Modified", self.date_time_string(int(mtime)))
        self.end_headers()
        if not head:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):   # the browser left (a reload, a closed tab): nothing to do
                pass

    def inside(self, sub: str, suffixes) -> Path | None:
        p = (ROOT / sub).resolve()
        ok = p.is_relative_to(ROOT) and p.is_file() and p.suffix in suffixes and not {".git", ".venv", "node_modules"} & set(p.relative_to(ROOT).parts)
        return p if ok else None

    def route(self, head=False):
        if not self.allowed():
            return
        path = self.path.split("?")[0].split("#")[0]
        try:
            if path in ("/", "/index.html"):
                return self.reply(dashboard().encode(), head=head)
            if path == "/pulse" and is_brief(q := urllib.parse.parse_qs(self.path.partition("?")[2]).get("b", [""])[0]):
                a = "fix" if "a=fix" in self.path else "build"
                return self.reply(json.dumps(pulse_data(q, a)).encode(), "application/json", head=head)
            if path == "/state":
                return self.reply(state_key().encode(), "text/plain", head=head)
            if path.startswith("/doc/") and (p := self.inside(path[5:], {".md"})):
                return self.reply(doc_page(p).encode(), mtime=p.stat().st_mtime, head=head)
            types = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
            if path.startswith("/raw/") and (p := self.inside(path[5:], types)):
                return self.reply(p.read_bytes(), types[p.suffix], mtime=p.stat().st_mtime, head=head)
            p = (ROOT / "reports" / path.lstrip("/")).resolve()
            if p.suffix == ".html" and p.is_file() and p.is_relative_to(ROOT / "reports"):
                return self.reply(p.read_bytes(), mtime=p.stat().st_mtime, head=head)
        except Exception as ex:                                # show the error instead of a dead page
            return self.reply(page("Error", f"<main><h1>Error</h1><pre>{e(type(ex).__name__ + ': ' + str(ex))}</pre></main>").encode(), code=500, head=head)
        self.send_error(404)

    do_GET = lambda self: self.route()
    do_HEAD = lambda self: self.route(head=True)

    def do_POST(self):
        if not self.allowed():
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
        try:
            if self.path == "/inbox":
                STATE.mkdir(exist_ok=True)
                stamp = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
                INBOX.write_text(f"Sent from the board {stamp}\n\n{raw}\n", encoding="utf-8")
                with open(STATE / "history.md", "a", encoding="utf-8") as f:
                    f.write(f"\n## {stamp}\n\n{raw}\n")
                msg = "saved"
            elif self.path == "/launch":
                b = json.loads(raw)
                msg = launch(str(b.get("action", "")), str(b.get("arg", "")).strip())
            elif self.path == "/comment":
                b = json.loads(raw)
                comment(str(b.get("path", "")), str(b.get("text", "")))
                msg = "saved"
            elif self.path == "/approve":
                approve(str(json.loads(raw).get("path", "")))
                msg = "approved"
            else:
                return self.send_error(404)
        except (ValueError, json.JSONDecodeError) as ex:
            return self.reply(str(ex).encode(), "text/plain; charset=utf-8", code=400)
        except Exception as ex:                         # a failed launch or write: say so instead of dropping the connection
            return self.reply(f"{type(ex).__name__}: {ex}".encode(), "text/plain; charset=utf-8", code=500)
        self.reply(msg.encode(), "text/plain; charset=utf-8")


def main():
    global PORT, ENV
    ap = argparse.ArgumentParser(description="workbench dashboard; run from the project root")
    ap.add_argument("command", nargs="?", choices=["serve", "check", "init"], default="serve")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="set in every session a button opens")
    a = ap.parse_args()
    if a.command == "init":
        made = init()
        print("created: " + ", ".join(made) if made else "nothing to create")
        return
    if a.command == "check":
        bad = check()
        print("\n".join(bad) if bad else "decision docs agree")
        sys.exit(1 if bad else 0)
    PORT, ENV = a.port, dict(kv.split("=", 1) for kv in a.env)
    print(f"workbench for {ROOT.name} at http://localhost:{PORT}/   (Ctrl-C to stop)", flush=True)
    try:
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except OSError as ex:
        sys.exit(f"port {PORT}: {ex.strerror}. Is a board already running? Try --port.")


if __name__ == "__main__":
    main()
