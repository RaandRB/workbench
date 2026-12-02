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

import collections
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
    return f'<a class="cid" href="/cards?c={d}" data-card="{d}" title="{t}">{d}</a>'


# ---------------------------------------------------------------- card trails: where a card lives once decided

CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".go", ".jl", ".r", ".R", ".m", ".c", ".h", ".cpp", ".hpp", ".java", ".kt", ".scala", ".sql", ".sh"}
CITE = re.compile(r"\b(?:decisions?|decided|cards?)\b[^\n]{0,60}", re.I)
SYM = re.compile(r"^(\s*)(?:async\s+)?(?:def|class|function|fn|func)\s+(\w+)")
FIND = re.compile(r"^(?:(\d+)\.\s+\*\*(.+?)\*\*|\*\*([A-Z]?\d+)\.\s*(.+?)\*\*)")


def _symbol(lines: list[str], i: int) -> str:
    """The function or class a cited line sits in ('module' when it is at the top level), as Class.method."""
    ind = len(lines[i]) - len(lines[i].lstrip())
    names = []
    for j in range(i, -1, -1):
        m = SYM.match(lines[j])
        if m and len(m[1]) < ind and (j < i or not names):
            names.append(m[2])
            ind = len(m[1])
            if ind == 0:
                break
    return ".".join(reversed(names)) or "module"


def code_cites(ids: set[str]) -> dict[str, dict[str, list[str]]]:
    """card id -> {file: [symbols]} for code that cites the card ('decision P1', 'decided M1', 'decisions S1, S4')."""
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    out: dict[str, dict[str, list[str]]] = {}
    for f in files:
        p = ROOT / f
        if p.suffix not in CODE_EXT or not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for i, ln in enumerate(lines):
            for m in CITE.finditer(ln):
                for c in CARD.findall(m[0]):
                    if c in ids:
                        syms = out.setdefault(c, {}).setdefault(f, [])
                        if (s := _symbol(lines, i)) not in syms:
                            syms.append(s)
    return out


def audit_findings(ids: set[str], cites: dict) -> list[dict]:
    """Every finding in docs/audits/*.md: its audit, severity, label, summary, and the cards it names or whose code it points at."""
    by_file: dict[str, set[str]] = {}
    for c, fs in cites.items():
        for f in fs:
            by_file.setdefault(f, set()).add(c)
    out = []
    for a in sorted(STEPS["audits"].glob("*.md")) if STEPS["audits"].exists() else []:
        txt = a.read_text(encoding="utf-8")
        for sec in re.finditer(r"^## Audit after part (\d+)[^\n]*\n(.*?)(?=^## Audit after part |\Z)", txt, re.M | re.S):
            sev, cur, rank = "", None, {}
            def close():
                if cur:
                    body = cur["text"]
                    direct = {c for c in CARD.findall(cur["summary"] + "\n" + body) if c in ids} - {cur["label"]}
                    via = {}
                    for f in set(re.findall(r"[\w./-]+\.\w{1,4}", cur["summary"] + "\n" + body)):
                        hits = [k for k in by_file if k == f or k.endswith("/" + f)]
                        for k in hits:
                            cs = by_file[k]
                            if len(cs) <= 3:
                                for c in cs - direct:
                                    via.setdefault(c, k)
                    out.append(dict(audit=rel(a), part=int(sec[1]), sev=cur["sev"], label=cur["label"], num=cur["num"], summary=cur["summary"], body=cur["text"], cards=sorted(direct), via=via))
            for ln in sec[2].splitlines():
                if ln.startswith("#"):
                    close(); cur = None
                    h = ln.lstrip("#").strip().lower()
                    sev = next((s for s in ("high", "medium", "low", "info") if h.startswith(s)), "")
                    continue
                m = FIND.match(ln)
                if m and sev:
                    close()
                    rank[sev] = rank.get(sev, 0) + 1
                    label = m[3] or f"{sev[0].upper()}{rank[sev]}"      # numbered lists: H1, M2 by severity
                    num = int(m[1]) if m[1] else None
                    summ = re.sub(r"[`*]", "", m[2] or m[4]).strip().rstrip(".")
                    cur = dict(sev=sev, label=label, num=num, summary=summ, text=ln[m.end():])
                elif cur:
                    cur["text"] += "\n" + ln
            close()
    return out


_TRAILS = [0.0, None]


def trails_cached(doc) -> dict:
    import time
    if time.time() - _TRAILS[0] > 3 or _TRAILS[1] is None:
        _TRAILS[:] = [time.time(), card_trails(doc)]
    return _TRAILS[1]


def card_trails(doc) -> dict:
    """card id -> what became of it: title, status, choice, the code citing it, the tests, the parts that built it,
    the audit findings that touch it, the deferred items that revisit it, and the cards that depend on it."""
    cards = doc["decisions"]
    ids = {d["id"] for d in cards}
    cites = code_cites(ids)
    T = {}
    for d in cards:
        cs = cites.get(d["id"], {})
        is_test = lambda f: bool(re.search(r"(^|/)tests?/|(^|/)test_|_test\.", f))
        T[d["id"]] = dict(title=plain(d["title"]), status=d.get("status", "open"), choice=plain(str(d.get("choice", ""))),
                          why=plain(d.get("why", ""))[:260], depends=d.get("depends", []), by=[],
                          code=[[f, s] for f, s in cs.items() if not is_test(f)], tests=sorted(f for f in cs if is_test(f)),
                          parts=[], audit=[], later=[], explain=[[plain(t), u] for t, u in d.get("links", []) if is_explainer(u)])
    for d in cards:
        for x in d.get("depends", []):
            if x in T:
                T[x]["by"].append(d["id"])
    for w in work():
        if not w["brief"]:
            continue
        btxt = (ROOT / w["brief"]).read_text(encoding="utf-8")
        for k, c in part_cards(btxt).items():
            for i in c:
                if i in T:
                    T[i]["parts"].append([w["title"], k, part_state(w, k)])
    for f in audit_findings(ids, cites):
        for c in f["cards"]:
            T[c]["audit"].append(dict(f, how="named"))
        for c, k in f["via"].items():
            T[c]["audit"].append(dict(f, how=f"via {k}"))
    later = next((items for t, items in stages(doc) if t == later_heading(doc)), [])
    for done, text in later:
        for c in set(CARD.findall(text)) & ids:
            T[c]["later"].append([bool(done), text[:160]])
    for t in T.values():
        t["audit"] = [{k: v for k, v in a.items() if k not in ("cards", "via", "body")} for a in t["audit"]]
    T["_findings"] = audit_findings(ids, cites)
    return T


def part_cards(brief: str) -> dict[int, list[str]]:
    """Part -> card ids, from the '**Cards:**' line of each '## Part k' section and the 'Needs a card' table."""
    out: dict[int, list[str]] = {}
    for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S):
        if (c := re.search(r"^\*{0,2}Cards?:?\*{0,2}:?\s*(.+)$", m[2], re.M)):
            out[int(m[1])] = list(dict.fromkeys(CARD.findall(c[1])))
    for ps, ids in card_table(brief):
        for k in ps:
            out.setdefault(k, [])
            out[k] += [i for i in ids if i not in out[k]]
    return out


def part_state(w, k: int) -> str:
    note = (ROOT / w["build"]).read_text(encoding="utf-8") if w.get("build") else ""
    ticks = note_parts(note).get(k, [])
    audited = set(map(int, re.findall(r"^## Audit after part (\d+)", (ROOT / w["audit"]).read_text(encoding="utf-8"), re.M))) if w.get("audit") else set()
    s = "done" if ticks and all(ticks) else "building" if ticks else "not started"
    return s + (", audited" if s == "done" and any(a >= k for a in audited) else "")


def chip(i, by_id, trails, latest=None, short=False):
    """A card on a part row: its id and short title (the id alone when an earlier part already showed it); a dot
    counting the latest audit's findings on it, red when one is high."""
    t = by_id.get(i)
    if not t:
        return ""
    hits = [a for a in trails.get(i, {}).get("audit", []) if latest and a["audit"] == latest[0] and a["part"] == latest[1]]
    sev = "high" if any(a["sev"] == "high" for a in hits) else "med"
    mark = (f'<span class="cfind {sev}" title="{len(hits)} finding(s) in the latest audit: {e(", ".join(a["label"] for a in hits))}">{len(hits)}</span>'
            if hits else "")
    title = e(plain(t["title"]))
    body = "" if short else f'<span class="ct">{title}</span>'
    return (f'<a class="cid cchip {t.get("status", "open")}{" again" if short else ""}" href="/cards?c={i}" data-card="{i}" title="{i}: {title}">'
            f'<b>{i}</b>{body}{mark}</a>')


# ---------------------------------------------------------------- the audit and its fixes

SEV = {"high": "H", "medium": "M", "low": "L", "info": "I"}


def fixes(note: str, k: int) -> tuple[str, dict[str, tuple[bool, str]]]:
    """The build note's '## Fixes after part k': its Status line, and finding label -> (done, what was done).
    A line is '- [x] M2 what' (ticked or not) or '- M2 -> change -> test' (written once done)."""
    m = re.search(rf"^## Fixes after part {k}\b[^\n]*\n(.*?)(?=^## |\Z)", note or "", re.M | re.S)
    if not m:
        return "", {}
    st = re.search(r"^Status:\s*(.+)$", m[1], re.M)
    out = {}
    for ln in m[1].splitlines():
        if (x := re.match(r"\s*- (?:\[([ xX])\] )?\**([HMLI]\d+)\b\**[:.]?\s*(.*)", ln)):
            text = x[3].strip()
            arrow = text.startswith("->") or "->" in text
            if arrow:
                text = " -> ".join(p.strip() for p in text.lstrip("-> ").split("->") if p.strip())
            out[x[2]] = ((x[1] or " ") != " " or arrow and not x[1], text)
    return (st[1] if st else ""), out


def picks(section: str) -> set[str] | None:
    """Labels the user picked in an audit's '## User picks' (all of them when it says 'all'); None before picks."""
    m = re.search(r"^## User picks[^\n]*\n(.*?)(?=^## |\Z)", section, re.M | re.S)
    if not m:
        return None
    body = "\n".join(ln for ln in m[1].splitlines() if not re.search(r"skip|not picked|left out", ln, re.I))
    if re.search(r"\ball (the )?findings\b|\bfix(es)? everything\b", body, re.I):
        return {"*"}
    return set(re.findall(r"\b([HMLI]\d+)\b", body))


def mini_md(text: str) -> str:
    """Enough markdown for an audit finding: nested '- ' lists, **bold**, `code`, paragraphs."""
    def inline(s):
        s = e(s)
        s = re.sub(r"\x60([^\x60]+)\x60", r"<code>\1</code>", s)
        return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    out, depth = [], []
    for ln in text.splitlines():
        if not ln.strip():
            continue
        m = re.match(r"(\s*)[-*] (.*)", ln)
        if m:
            ind = len(m[1])
            while depth and ind < depth[-1]:
                out.append("</li></ul>"); depth.pop()
            if not depth or ind > depth[-1]:
                out.append("<ul><li>"); depth.append(ind)
            else:
                out.append("</li><li>")
            out.append(inline(m[2]))
        elif depth:
            out.append(" " + inline(ln.strip()))
        else:
            out.append(f"<p>{inline(ln.strip())}</p>")
    out += ["</li></ul>"] * len(depth)
    return "".join(out)


def finding_gist(f) -> tuple[str, str]:
    """(where, gist): the file the headline points at, and 1-3 lines in plain words: the headline's claim plus the first
    sentence of what the auditor found."""
    head = f["summary"]
    where = ""
    loc = r"(?:[\w./-]+\.\w{1,4}(?::[\d\-–,]+)?|Build note(?: lines?)?(?: [\d\-–]+)?|Brief)(?:\s*\([^)]*\))?"
    if (m := re.match(rf"^({loc}(?:\s*(?:and|,)\s*{loc})*):\s*(.*)$", head)):
        where, head = m[1], m[2]
    if not head.strip():                     # the headline is only a place: the claim is in the body
        head = ""
    head = head[:1].upper() + head[1:]
    lines_ = [ln for ln in f.get("body", "").splitlines() if ln.strip()]
    pick = next((ln for ln in lines_ if re.match(r"\s*[-*]\s*\*\*(What|Problem)\b", ln)), lines_[0] if lines_ else "")
    first = re.sub(r"^\s*[-*]\s*(\*\*[^*]+\*\*:?\s*)?", "", pick)
    first = re.sub(r"[\x60*]", "", first)
    sent = re.split(r"(?<=[.;])\s+(?=[A-Z])", first)[0].strip()
    tail = sent[0].upper() + sent[1:] if sent and len(sent) > 12 else ""
    gist = (head.rstrip(".") + ". " + tail).strip() if head else tail or where
    return where, gist


SMALL_ACROSS = "<small>shapes every step below</small>"


def side_map(doc, by_id, ws) -> str:
    """The card families as a pipeline read top to bottom, beside the build: what each letter stands for, what it hands
    on (a group's 'makes'), its cards as ids (title on hover, trail on click), a dot for the latest audit's findings and
    a ring on the cards of the part being built. 'across: true' groups shape every step; 'into: <id>' joins a step."""
    groups = doc.get("groups") or []
    if not groups:
        return ""
    T = trails_cached(doc)
    latest, now = None, set()
    for w in ws:
        if w.get("audit"):
            aud = sorted(map(int, re.findall(r"^## Audit after part (\d+)", (ROOT / w["audit"]).read_text(encoding="utf-8"), re.M)))
            if aud:
                latest = (w["audit"], aud[-1])
        if w.get("brief") and w.get("build"):
            k = next_part((ROOT / w["build"]).read_text(encoding="utf-8"))
            now |= set(part_cards((ROOT / w["brief"]).read_text(encoding="utf-8")).get(k or 0, []))
    def tok(d):
        i = d["id"]
        hits = [a for a in T.get(i, {}).get("audit", []) if latest and a["audit"] == latest[0] and a["part"] == latest[1]]
        dot = f'<i class="{"high" if any(a["sev"] == "high" for a in hits) else "med"}"></i>' if hits else ""
        return (f'<a class="cid tok {d.get("status", "open")}{" now" if i in now else ""}" href="/cards?c={i}" data-card="{i}" '
                f'title="{i}: {e(plain(d["title"]))}{f" ({len(hits)} finding(s) in the latest audit)" if hits else ""}">{i}{dot}</a>')
    def row(g, cls=""):
        ds = [d for d in doc["decisions"] if d.get("group") == g["id"]]
        return (f'<div class="sm-row {cls}" data-fam="{e(g.get("prefix", ""))}"><span class="sm-l">{e(g.get("prefix", ""))}</span>'
                f'<div class="sm-body"><b>{e(g["title"])}</b>{SMALL_ACROSS if cls == "across" else ""}<div class="sm-toks">{"".join(tok(d) for d in ds)}</div></div></div>')
    across = [g for g in groups if g.get("across")]
    joins = {g["into"]: g for g in groups if g.get("into")}
    flow = [g for g in groups if not g.get("across") and not g.get("into")]
    out = [row(g, "across") for g in across]
    out.append('<div class="sm-spine">')
    for i, g in enumerate(flow):
        if (j := joins.get(g["id"])):
            out.append(row(j, "join") + f'<div class="sm-edge join"><span>{e(j.get("makes", ""))}</span></div>')
        out.append(row(g))
        if i < len(flow) - 1:
            out.append(f'<div class="sm-edge"><span>{e(g.get("makes", ""))}</span></div>')
        elif g.get("makes"):
            out.append(f'<div class="sm-out">{e(g["makes"])}</div>')
    out.append("</div>")
    legend = ('<p class="sm-key"><span><a class="tok now demo">R4</a> in the part being built</span>'
              '<span><a class="tok demo">P2<i class="high"></i></a> findings in the latest audit</span></p>')
    return (f'<aside class="sidemap" aria-label="Card map"><h3>Card map</h3><p class="sm-lede">Each letter is a family of decisions, '
            f'in the order data flows through the model. Hover a family to find its cards in the build; click a card for what became of it.</p>'
            f'{"".join(out)}{legend}</aside>')


MAP_JS = r"""<script>
(() => {
  const fam = id => (id || "").replace(/\d+$/, "");
  const lit = (f, on) => {
    document.querySelectorAll(".sm-row[data-fam]").forEach(r => r.classList.toggle("hl", on && r.dataset.fam === f));
    document.querySelectorAll(".plist [data-card], .findings [data-card]").forEach(a => a.classList.toggle("hl", on && fam(a.dataset.card) === f));
    document.body.classList.toggle("fam-hl", on);
  };
  document.querySelectorAll(".sm-row[data-fam]").forEach(r => {
    r.addEventListener("mouseenter", () => lit(r.dataset.fam, true)); r.addEventListener("mouseleave", () => lit(r.dataset.fam, false));
  });
  document.querySelectorAll(".plist [data-card], .findings [data-card]").forEach(a => {
    a.addEventListener("mouseenter", () => document.querySelectorAll(".sm-row[data-fam]").forEach(r => r.classList.toggle("hl", r.dataset.fam === fam(a.dataset.card))));
    a.addEventListener("mouseleave", () => document.querySelectorAll(".sm-row.hl").forEach(r => r.classList.remove("hl")));
  });
})();
</script>"""


def running(action, brief):
    """The start time (HH:MM) of a session on this brief that is still running, from the marker its launch script writes."""
    f = STATE / "running" / f"{action}--{Path(brief).name}"
    try:
        pid, started = f.read_text().split()[:2]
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


def build_progress(brief, note, audit=None, after=None, ids_only=False):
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
    doc_ = load()
    by_id_, trails_ = {c["id"]: c for c in doc_["decisions"]}, trails_cached(doc_)
    pc = part_cards(btxt)
    latest = (rel(ROOT / audit), max(audited)) if audited else None
    full = lambda k: bool(rows[k]) and all(it[0] for it in rows[k])
    cur = next((k for k, _ in parts if not full(k)), None)
    cells, n_done, seen = [], 0, set()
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
        chips = "".join(chip(i, by_id_, trails_, latest, short=ids_only or i in seen).replace(" again" if ids_only else "\0", "") for i in pc.get(k, []))
        seen.update(pc.get(k, []))
        cells.append(f'<li class="{state}" id="part-{k}">{pill}<span class="ptitle">{e(title)}{sub}</span><span class="pcards">{chips}</span><span class="pstate">{where}</span></li>' + (f'<li class="aud-row">{after[k]}</li>' if after and k in after else ""))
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
    parts_ = action in ("build", "fix") and not marker_label(action, brief)
    return (f'<div class="live{"" if parts_ else " noparts"}{" nonote" if action not in ("build", "fix") else ""}" data-brief="{e(brief)}" data-action="{action}">'
            f'<span class="dot"></span><b class="l-what">{e(d["said"] or what)}</b>'
            f'<span class="l-bar"><i style="width:{pct}%"></i></span><span class="l-n">{e(ticks)}</span><span class="l-last">{e(last)}</span>'
            f'<span class="l-next" title="The hook asks the build session to update the ticks and Status line of its note at this interval, when its next step runs"></span></div>')


def pulse_file(brief: str, action: str) -> Path:
    """Build and fix share the brief's pulse (one build session at a time); the other steps each have their own."""
    name = Path(brief).name
    return STATE / "pulse" / (f"{name}.json" if action in ("build", "fix") else f"{name}.{action}.json")


def headless(action: str, brief: str) -> bool:
    """The session runs as claude -p under its launch script (no terminal to close): it ends by itself."""
    try:
        pid = (STATE / "running" / f"{action}--{Path(brief).name}").read_text().split()[0]
        for d in Path("/proc").iterdir():
            if d.name.isdigit():
                try:
                    if (d / "stat").read_text().rsplit(")", 1)[1].split()[1] == pid:
                        argv = (d / "cmdline").read_bytes().split(b"\0")
                        if any(Path(a.decode()).name == "claude" for a in argv[:2]) and b"-p" in argv:
                            return True
                except (OSError, IndexError):
                    pass
    except (OSError, IndexError):
        pass
    return False


def pulse_data(brief: str, action: str) -> dict:
    """What a running session did last (the pulse file build_pulse.py writes after every tool call) and where its checklist stands:
    the latest '## Fixes after part k' section for a fix, else the first part not fully ticked."""
    name = Path(brief).name
    try:
        p = json.loads(pulse_file(brief, action).read_text())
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
            open_ = ((f"{what} session is running (started {t}) and ends by itself; the buttons are for after it. ") if headless(a, b) else
                     f"{what} session is open (started {t}). If it has finished, close it (/exit); the buttons are for after that. ")
            open_ = (open_
                     + (live(b, a) if a in ("build", "fix") and not _COMPACT else ""))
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
    prog = "" if _COMPACT else build_progress(b, w["build"], w["audit"])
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


def todo(doc, ws, raw=False):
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
    if raw:
        return out
    def box(t, b):
        if '<ol class="plist">' not in t:
            return f'<div class="todo"><div class="todo-text">{t}</div><div>{b}</div></div>'
        head, rest = t.split('<ol class="plist">', 1)
        return (f'<div class="todo track"><div class="track-head"><div class="todo-text">{head}</div><div class="track-btns">{b}</div></div>'
                f'<div class="track-cols" aria-hidden="true"><span></span><span>Part</span><span>Cards</span><span>State</span></div>'
                f'<ol class="plist">{rest}</div>')
    return "".join(box(t, b) for t, b in out)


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


# ---------------------------------------------------------------- the decisions board

def is_explainer(u: str) -> bool:
    """A link to a page that explains the card: a built HTML page, or a note in docs/notes."""
    u = u.split("#")[0]
    return u.endswith(".html") or "docs/notes/" in u


def explains(doc) -> dict:
    """Page file name -> ids of the cards that link it."""
    out = {}
    for d in doc["decisions"]:
        for _, u in d.get("links", []):
            if is_explainer(u):
                out.setdefault(Path(u.split("#")[0]).name, []).append(d["id"])
    return {k: sorted(set(v), key=v.index) for k, v in out.items()}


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
    expl = [(t, u) for t, u in d.get("links", []) if is_explainer(u)]
    links = "".join(f'<a href="{e(u)}">{e(t)}</a>' for t, u in d.get("links", []) if not is_explainer(u))
    expl = (f'<p class="explain">{"".join(f"<a class={chr(34)}btn{chr(34)} href={chr(34)}{e(u)}{chr(34)}>Read the explainer: {e(t)}</a>" for t, u in expl)}</p>' if expl else "")
    text = f"""<div class="dec-text">{expl}<p class="why"><b>Why it matters.</b> {d.get("why", "")}</p>{f'<ul class="ctx">{ctx}</ul>' if ctx else ""}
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


# ---------------------------------------------------------------- views: a left rail and four pages (Now, Build, Cards, Library)
# One spine: stage -> part -> card -> finding. Every view shares the rail; card chips link to /cards?c=ID and open the
# card panel where they are clicked; parts link to /build?w=<work>#part-k; findings to /build?w=<work>#<label>.

_COMPACT = False                                   # next_step / _step without the progress track and the live strip


def todo_items(doc, ws) -> list[tuple[str, str]]:
    """todo()'s (text, buttons) items, without the build track: the Now view's list."""
    global _COMPACT
    _COMPACT = True
    try:
        return todo(doc, ws, raw=True)
    finally:
        _COMPACT = False


ACTIONS = ("build", "fix", "audit", "spec", "revise", "revise-audit")


def marker_label(a, brief) -> str:
    """The words a launch script wrote after pid and start time in its marker: what the session is doing, when it is
    not the plain step (a card change run as a build session, say)."""
    try:
        return " ".join((STATE / "running" / f"{a}--{Path(brief).name}").read_text().split()[2:])
    except OSError:
        return ""


def live_sessions(ws) -> list:
    """(work, action, started, label) of every running session."""
    return [(w, a, t, marker_label(a, w["brief"])) for w in ws for a in ACTIONS if w.get("brief") and (t := running(a, w["brief"]))]


def live_session(ws):
    """(work, action, started) of the first running session, or None."""
    ls = live_sessions(ws)
    return ls[0][:3] if ls else None


def current_work(ws, name=None):
    """The work a view is about: the named one, else the one a session runs on, else the first with a build note."""
    if name and (w := next((w for w in ws if w["name"] == name), None)):
        return w
    if (ls := live_session(ws)):
        return ls[0]
    return next((w for w in ws if w.get("build")), ws[0] if ws else None)


def part_count(w) -> tuple[int, int]:
    """(parts built, parts in the brief) for a work."""
    if not (w and w.get("brief")):
        return 0, 0
    n = max((k for k, _ in parts((ROOT / w["brief"]).read_text(encoding="utf-8"))), default=0)
    if not w.get("build"):
        return 0, n
    nxt = next_part((ROOT / w["build"]).read_text(encoding="utf-8"))
    return (n if nxt is None else min(n, nxt - 1)), n


def wurl(w, frag=""):
    return f'/?w={urllib.parse.quote(w["name"])}' + (f"#{frag}" if frag else "")


def rail(view, doc, ws) -> str:
    g = git()
    ls = live_session(ws)
    items = todo_items(doc, ws)
    waits = bool(items) and not items[0][0].startswith("Nothing waits")
    dot = "run" if ls else "wait" if waits else ""
    w = current_work(ws)
    built, n = part_count(w)
    cards = doc["decisions"]
    nopen = sum(d.get("status", "open") in ("open", "draft") for d in cards)
    link = lambda v, href, label, extra="": (f'<a href="{href}" class="{"on" if v == view else ""}"' + (' aria-current="page"' if v == view else "")
                                             + f'><span class="r-l">{label}</span>{extra}</a>')
    nav = (link("now", "/", "Now", f'<i class="rdot {dot}" title="{"a session is running" if dot == "run" else "something waits on you" if dot else "idle"}"></i>')
           + link("cards", "/cards", "Cards", f'<span class="r-n{" warn" if nopen else ""}">{nopen or len(cards)}</span>')
           + link("library", "/library", "Library"))
    return (f'<nav class="rail" aria-label="Views"><a class="r-proj" href="/">{e(doc["board"].get("project", ROOT.name))}</a>'
            f'<span class="r-branch">{e(g["branch"])}</span><div class="r-nav">{nav}</div>'
            f'<button type="button" class="btn r-start" data-drawer>Start a session</button>'
            f'<p class="r-foot"><b>{g["dirty"]}</b> uncommitted files<br>last commit {e(g["last"])}</p></nav>')


def drawer(doc, ws) -> str:
    """Start a session: the one recommended next action first, the other steps under it."""
    items = todo_items(doc, ws)
    rec = next(((t, b) for t, b in items if b), None)
    top = (f'<div class="dr-rec"><p>{rec[0]}</p><div class="dr-btns">{rec[1]}</div></div>' if rec else
           '<p class="hint">Nothing is queued. Pick a step below.</p>')
    return (f'<aside id="drawer" hidden aria-label="Start a session"><header><h3>Start a session</h3>'
            f'<button type="button" class="pclose" data-drawer aria-label="Close">×</button></header>'
            f'<p class="hint">Each button opens a terminal with Claude in this repo, already working on that step.</p>'
            f'<h4>Next</h4>{top}<h4>Other steps</h4><div class="launch">{launch_panel(doc, ws)}</div></aside>')


def shell(view, title, body, scripts="", doc=None, ws=None) -> str:
    doc = doc or load()
    ws = ws if ws is not None else work()
    return page(title, f'<div class="shell">{rail(view, doc, ws)}<main class="view v-{view}">{body}</main></div>{drawer(doc, ws)}'
                       f'<div id="toast" role="status"></div>', COMMON_JS + scripts + panel_js(doc))


# ---- audit, one section at a time

def audit_data(w):
    """{part k: (findings, picks, fix status, fixes, picked())} for a work's audit, newest last."""
    if not w.get("audit"):
        return {}
    allf = trails_cached(load()).get("_findings", [])
    atxt = (ROOT / w["audit"]).read_text(encoding="utf-8")
    note = (ROOT / w["build"]).read_text(encoding="utf-8") if w.get("build") else ""
    secs = {int(m[1]): m[2] for m in re.finditer(r"^## Audit after part (\d+)[^\n]*\n(.*?)(?=^## Audit after part |\Z)", atxt, re.M | re.S)}
    out = {}
    for k in sorted(secs):
        fs = [f for f in allf if f["audit"] == w["audit"] and f["part"] == k]
        pk = picks(secs[k])
        status, fx = fixes(note, k)
        by_rank = {f["label"] for f in fs}
        by_num = {f"{SEV[f['sev']]}{f['num']}": f["label"] for f in fs if f.get("num")}
        if by_num and any(x not in by_rank for x in fx) and all(x in by_num for x in fx):
            fx = {by_num[x]: v for x, v in fx.items()}
            if pk and "*" not in pk:
                pk = {by_num.get(x, x) for x in pk}
        picked = (lambda pk_: lambda f: pk_ is not None and ("*" in pk_ or f["label"] in pk_))(pk)
        out[k] = (fs, pk, status, fx, picked)
    return out


def audit_stats(d) -> dict:
    fs, pk, status, fx, picked = d
    n_pick = sum(map(picked, fs))
    n_done = sum(1 for f in fs if picked(f) and fx.get(f["label"], (False,))[0])
    if pk is None:
        phase, cls = "Waiting for your picks: read the audit and say which to fix.", "wait"
    elif n_done == n_pick:
        phase, cls = f"All {n_pick} picked findings fixed.", "ok"
    elif fx or status:
        phase, cls = f"Fixing: {n_done} of {n_pick} done.", "run"
    else:
        phase, cls = f"{n_pick} picked, no fix session has started.", "wait"
    counts = {s: sum(f["sev"] == s for f in fs) for s in SEV if any(f["sev"] == s for f in fs)}
    return dict(n=len(fs), n_pick=n_pick, n_done=n_done, phase=phase, cls=cls, counts=counts, status=status)


def findings_html(w, k, d, by_id, latest) -> str:
    fs, pk, status, fx, picked = d
    items = []
    for f in fs:
        done, what = fx.get(f["label"], (False, ""))
        state = ("fixed" if done else "to fix") if picked(f) else "not picked"
        cards = "".join(chip(c, by_id, {}, None, short=True).replace(" again", "") for c in sorted(set(f["cards"]) | set(f["via"])) if c in by_id)
        where, gist = finding_gist(f)
        full = mini_md(f.get("body", ""))
        fid = f["label"] if latest else f"a{k}-{f['label']}"
        where_html = f'<code class="fwhere">{e(where.replace(chr(96), ""))}</code>' if where else ""
        full_html = (f'<details class="ffull"><summary>Read the full finding</summary><div class="ftext"><p><b>{e(f["summary"])}</b></p>{full}</div></details>'
                     if full else "")
        items.append(f'<li class="f {f["sev"]} {state.replace(" ", "-")}" id="{fid}"><a class="flab" href="{wurl(w, fid)}">{e(f["label"])}</a>'
                     f'<div class="fsum">' + (f'<span class="falias" id="a{k}-{f["label"]}"></span>' if latest else "") + f'<p class="fgist">{e(gist)}</p><p class="fmeta">{where_html}'
                     + (f'<span class="ftouch">touches {cards}</span>' if cards else "") + "</p>"
                     + (f'<p class="fwhat">Fixed: {e(what)}</p>' if what else "") + full_html
                     + f'</div><span class="fstate">{state}</span></li>')
    return f'<ol class="findings">{"".join(items)}</ol>'


def audit_block(w, k, d, by_id, latest) -> str:
    s = audit_stats(d)
    counts = " ".join(f'<span class="sevc {sv}">{c} {sv}</span>' for sv, c in s["counts"].items())
    meter = f'<span class="ameter"><i style="width:{100 * s["n_done"] / s["n_pick"] if s["n_pick"] else 0:.0f}%"></i></span>' if s["n_pick"] else ""
    st = s["status"].replace(chr(96), "") if s["status"] else ""
    head = (f'<div class="ab-head"><b>Audit after part {k}</b><span class="acounts">{counts}</span>'
            f'<a class="btn" href="/doc/{w["audit"]}">Read the audit</a></div>')
    if latest:
        return (f'<div class="audblock" id="audit">{head}<div class="aphase {s["cls"]}"><b>{s["phase"]}</b>{meter}'
                + (f'<span class="astatus">{e(st.replace("**", ""))}</span>' if st else "") + f'</div>{findings_html(w, k, d, by_id, True)}</div>')
    return (f'<details class="audblock old" id="audit-{k}"><summary><b>Audit after part {k}</b>: {s["n"]} findings, {s["n_pick"]} picked, '
            f'{s["n_done"]} of {s["n_pick"]} fixed</summary>{findings_html(w, k, d, by_id, False)}</details>')


# ---- Now

def doing(w, a) -> str:
    """What a session is doing, in a few plain words."""
    built, n = part_count(w)
    return {"build": f"Part {built + 1} of {n} being built" if n and built < n else "Being built",
            "fix": "Audit findings being fixed", "audit": "Built parts being audited", "spec": "Spec being updated",
            "revise": "Your comments on the brief being answered", "revise-audit": "Your comments on the audit being answered"}.get(a, a)


def band(doc, ws) -> str:
    """The one bold element: the running session, or else the next action, in the same place and shape."""
    lss = live_sessions(ws)
    if lss:
        out = []
        for w, a, t, label in lss:
            where = label or doing(w, a)
            what = ""
            btns = (f'<a class="btn" href="/doc/{w["build"]}">Build note</a>' if w.get("build") else "") + \
                   (f'<a class="btn" href="/doc/{w["audit"]}">Audit</a>' if w.get("audit") else "")
            strip = live(w["brief"], a) if a in ("build", "fix") else ""
            out.append(f'<div class="b-sess"><div class="b-top">{f"<span class=b-kind>{what}</span>" if what else ""}'
                       f'<b class="b-what">{e(where or w["title"])}</b><span class="b-when">{e(w["title"].split(":")[0])}, started {e(t)}</span></div>'
                       f'{strip}<div class="b-btns">{btns}</div></div>')
        head = f'<h2 class="b-h"><span class="b-pulse"></span>Running now{f": {len(lss)} sessions" if len(lss) > 1 else ""}</h2>'
        return f'<section class="band run" aria-label="Running now">{head}{"".join(out)}</section>'
    items = todo_items(doc, ws)
    t, b = next(((t, b) for t, b in items if b), items[0] if items else ("Nothing waits on you.", ""))
    return (f'<section class="band next" aria-label="Next"><div class="b-top"><span class="b-kind">Next</span></div>'
            f'<p class="b-text">{t}</p><div class="b-btns">{b}</div></section>')


def note_items(note: str) -> dict:
    """{part: [[done, text, [[done, text], ...]], ...]} from the build note's '## Part k' sections; an indented checkbox
    is a sub-step, an indented plain line continues the last item."""
    out = {}
    for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", note, re.M | re.S):
        its = []
        for ln in m[2].splitlines():
            if (c := re.match(r"(\s*)- \[([ xX])\] (.*)", ln)):
                if c[1] and its:
                    its[-1][2].append([c[2] != " ", c[3]])
                else:
                    its.append([c[2] != " ", c[3], []])
            elif its and ln.startswith("  ") and ln.strip():
                (its[-1][2][-1] if its[-1][2] else its[-1])[1] += " " + ln.strip()
        out[int(m[1])] = its
    return out


def checklist(its, planned=()) -> str:
    untick = lambda t: re.sub("\x60([^\x60]+)\x60", r"\1", t).replace("**", "")
    def li(d, t, subs):
        if not subs:
            return f'<li class="{"done" if d else ""}">{e(untick(t))}</li>'
        inner = "".join(f'<li class="{"done" if sd else ""}">{e(untick(st))}</li>' for sd, st in subs)
        return (f'<li class="group {"done" if d else ""}"><b>{e(untick(t).rstrip(":"))}</b> '
                f'<span class="subcount">{sum(sd for sd, _ in subs)} of {len(subs)} steps</span><ul class="items sub">{inner}</ul></li>')
    if its:
        return f'<ul class="items">{"".join(li(*it) for it in its)}</ul>'
    if planned:
        return (f'<p class="hint">Not started. The brief sets these {len(planned)} statements for it:</p>'
                f'<ul class="items">{"".join(f"<li class=planned>{e(untick(t))}</li>" for t in planned)}</ul>')
    return '<p class="hint">Not started, and the brief lists no statements for it.</p>'


def stage_list(w, by_id) -> str:
    """Every part of the current work: number, title, a bar of its ticked statements and its state; open, it shows the
    build note's checklist for it and the audit that followed it, findings and all. The part in progress starts open."""
    if not (w and w.get("brief")):
        return ""
    btxt = (ROOT / w["brief"]).read_text(encoding="utf-8")
    ps = parts(btxt)
    if not ps:
        return ""
    note = (ROOT / w["build"]).read_text(encoding="utf-8") if w.get("build") else ""
    its_by = note_items(note)
    nxt = next_part(note) if note else 1
    due = set(audit_plan(btxt, None, None)["due"])
    pc = part_cards(btxt)
    ad = audit_data(w)
    building = bool(running("build", w["brief"])) and not marker_label("build", w["brief"])
    waits_ = waiting(btxt, {c["id"]: c.get("status", "open") for c in load()["decisions"]})
    rows = []
    for k, title in ps:
        its = its_by.get(k, [])
        ticked, total = sum(i[0] for i in its), len(its)
        done = bool(its) and ticked == total
        if done:
            word, cls = f"built, {total} statements", "done"
        elif k in waits_:
            word, cls = f"waits on {', '.join(waits_[k])}", "wait"
        elif k == nxt:
            word, cls = ("being built" if building else "next") + (f", {ticked} of {total}" if total else ""), "now"
        else:
            word, cls = "not started", ""
        bar = f'<span class="pl-bar"><i style="width:{100 * ticked / total if total else 0:.0f}%"></i></span>'
        aud, block = "", ""
        if k in ad:
            s = audit_stats(ad[k])
            aud = f'<span class="pl-aud {s["cls"]}">audit: {s["n_done"]} of {s["n_pick"]} picked fixes done</span>'
            block = audit_block(w, k, ad[k], by_id, k == max(ad))
        elif k in due:
            aud = '<span class="pl-aud plan">audit planned after</span>'
        chips = "".join(chip(i, by_id, {}, None, short=True) for i in pc.get(k, []) if i in by_id)
        planned = brief_statements(btxt, k) if not its else ()
        more = (f'<div class="pl-more"><p class="pl-cards"><span class="hint">Cards</span> {chips}'
                + (f' <a class="pl-read" href="/doc/{w["build"]}">Build note</a>' if its else "") + f'</p>{checklist(its, planned)}{block}</div>')
        rows.append(f'<details class="pl-row {cls}" id="part-{k}"{" open" if cls == "now" else ""}><summary><span class="pl-n">{k}</span>'
                    f'<span class="pl-t">{e(title)}</span>{bar}<span class="pl-st">{word}</span>{aud}</summary>{more}</details>')
    return f'<div class="partlist">{"".join(rows)}</div>'


STEP_NAME = {"build": "Build", "fix": "Fix", "audit": "Audit", "spec": "Spec", "revise": "Approve", "revise-audit": "Fix"}


STEP_MEANING = {
    "scope": "The questions that block building, as draft cards; you keep, drop or reword them.",
    "research": "Each kept question explained on a page: options, evidence, a recommendation, an independent challenge.",
    "decide": "You choose on each card; a session records the choices in the cards, SPEC and README.",
    "design": "How the code will be laid out to carry out the cards.",
    "brief": "The design cut into parts, each with the statements a build must make true.",
    "approve": "You read the brief and approve it, or comment and a session answers.",
    "build": "A session per part: code and tests until the build note ticks every statement.",
    "audit": "An independent session checks the built parts against brief, design and cards.",
    "fix": "You pick which findings to fix; a session fixes them.",
    "spec": "SPEC and README are brought up to date and the stage closes.",
}


PHASE_JS = """<script>
// one phase open at a time; the others fold sideways to a tab. A click on a tab opens it; the choice survives the page's auto-reload
{ const box = document.querySelector(".phases"), cur = (box.querySelector(".ph.cur") || {}).dataset?.ph;
  const show = name => box.querySelectorAll(".ph").forEach(p => { const on = p.dataset.ph === name;
    p.classList.toggle("open", on); p.querySelector(".ph-tab").setAttribute("aria-expanded", on); });
  const s = JSON.parse(sessionStorage.getItem("wb-ph") || "null");
  if (s && s.cur === cur) show(s.open);                       // a phase change on the server brings the focus back to the current one
  box.addEventListener("click", ev => { const t = ev.target.closest(".ph-tab"); if (!t) return;
    const name = t.parentElement.dataset.ph; show(name); sessionStorage.setItem("wb-ph", JSON.stringify({cur, open: name})); }); }
</script>"""


def flow(doc, ws, w, others="") -> str:
    """The whole workflow for the current work, one box per step: what it is, where it stands, a link to its file.
    The step that runs now, or is next, is marked."""
    cards = doc["decisions"]
    n_open = sum(c.get("status", "open") in ("open", "draft") for c in cards)
    lss = live_sessions(ws)
    run = {}
    for x, a, _, lab in lss:
        if x is w:
            run[{"revise": "approve", "revise-audit": "fix"}.get(a, a)] = lab
    st = {}
    fresh = sum(c.get("status") == "draft" and not c.get("kept") for c in cards)
    kept = sum(c.get("status") == "draft" and bool(c.get("kept")) for c in cards)
    opn = sum(c.get("status", "open") == "open" for c in cards)
    dec = len(cards) - fresh - kept - opn
    st["scope"] = ("now", f"{fresh} questions to keep or drop", "/cards") if fresh else ("done", f"{len(cards)} questions", "/cards")
    st["research"] = ("now" if kept and not fresh else "", f"{kept} kept questions to research", "/cards") if kept else ("done", f"{opn + dec} researched", "/cards")
    st["decide"] = ("now" if opn and not (fresh or kept) else "", f"{opn} wait on your choice", "/cards") if opn else ("done", f"{dec} of {len(cards)} decided", "/cards")
    if not w:
        st["design"] = ("now" if not n_open else "", "not started", "")
        for k in ("brief", "approve", "build", "audit", "fix", "spec"):
            st[k] = ("", "", "")
    else:
        rd = lambda r: (ROOT / r).read_text(encoding="utf-8") if r else None
        plan = audit_plan(rd(w["brief"]) or "", rd(w["build"]), rd(w["audit"])) if w["brief"] else None
        built, n = part_count(w)
        ad = audit_data(w)
        s = audit_stats(ad[max(ad)]) if ad else None
        st["design"] = ("done", "written", f'/doc/{w["design"]}') if w["design"] else ("now", "not written", "")
        st["brief"] = ("done", f"{n} parts" if n else "written", f'/doc/{w["brief"]}') if w["brief"] else ("", "not written", "")
        st["approve"] = (("done", "approved", f'/doc/{w["brief"]}') if w["approved"] else
                         ("", "", "") if not w["brief"] else ("now", "waits on you" if w["comments"] != "open" else "your comments open", f'/doc/{w["brief"]}'))
        st["build"] = ("done" if plan and not plan["next"] else "", f"{built} of {n} parts built" if n else ("not started" if not w["build"] else "started"), "#parts")
        due = plan["due"] if plan else []
        st["audit"] = ("done" if plan and due and set(due) <= set(plan["done"]) else "",
                       f'{len(plan["done"])} of {len(due)} planned audits done' if plan else "", f'/doc/{w["audit"]}' if w["audit"] else "")
        st["fix"] = ("done" if s and s["n_pick"] and s["n_done"] >= s["n_pick"] and not (plan and plan["fix"]) else "",
                     f'{s["n_done"]} of {s["n_pick"]} picked fixes done' if s and s["n_pick"] else ("nothing picked yet" if s else ""), "#audit" if s else "")
        st["spec"] = ("done", "updated", "") if w["spec"] else ("", "", "")
        if not run and w["brief"] and w["approved"] and plan:        # mark the next step
            nxt = ("audit" if plan["pending"] else "fix" if plan["fix"] else "build" if plan["next"] else "spec" if not w["spec"] else None)
            if nxt and st[nxt][0] != "done":
                st[nxt] = ("now",) + st[nxt][1:]
    # the phases: steps a session runs, and (you) the points where the user acts; work loops inside a phase
    you = {"keep": ("Keep or drop the questions", "now" if fresh else ("done" if not fresh else "")),
           "choose": ("Choose on the cards", "now" if opn and not (fresh or kept) else ("done" if not opn else "")),
           "approve": ("Approve the brief", st["approve"][0]),
           "pick": ("Pick the fixes", "done" if st["fix"][0] == "done" else "")}
    phases = [("Decide", "repeats", "a design or build that meets a new question sends it back here",
               [("scope", "Scope"), ("you", "keep"), ("research", "Research"), ("you", "choose"), ("decide", "Record")]),
              ("Plan", "until approved", "a comment on the brief gets an answer and a revised brief",
               [("design", "Design"), ("brief", "Brief"), ("you", "approve")]),
              ("Build", "per part", "build a part; at the planned parts an audit; you pick fixes; then the next part",
               [("build", "Build a part"), ("audit", "Audit"), ("you", "pick"), ("fix", "Fix")]),
              ("Close", "", "then the next stage starts at Decide", [("spec", "Spec")])]
    def step(kind, label_or_you):
        if kind == "you":
            k = label_or_you
            label, state = you[k]
            return (f'<li class="ph-s you {state}" title="You act here"><span class="ph-n">{label}</span>'
                    f'<span class="you-chip">you</span></li>')
        k, label = kind, label_or_you
        state, words, href = st[k]
        if k in run:
            state, words, href = "run", run[k] or doing(w, {"approve": "revise"}.get(k, k)), "#top"
        name = f'<a href="{href}">{e(label)}</a>' if href else e(label)
        return (f'<li class="ph-s {state}" title="{e(STEP_MEANING.get(k, ""))}"><span class="ph-n">{name}</span>'
                f'{f"<span class=ph-w>{e(words)}</span>" if words else ""}</li>')
    def ph_state(steps):
        ks = [kd for kd, _ in steps if kd != "you"]
        if any(k in run or st[k][0] in ("now", "run") for k in ks) or any(you[k][1] == "now" for kd, k in steps if kd == "you"):
            return "cur"
        return "done" if all(st[k][0] == "done" for k in ks) else ""
    states = [ph_state(ph[3]) for ph in phases]
    if "cur" not in states and "" in states:                 # nothing due: the first unfinished phase is where the work is
        states[states.index("")] = "cur"
    def mark(kd_k_list):                                         # what a closed phase shows: the step running or due, else its state
        for kd, k in kd_k_list:
            if kd != "you" and kd in run:
                return "running"
        for kd, k in kd_k_list:
            if (kd == "you" and you[k][1] == "now") or (kd != "you" and st[kd][0] == "now"):
                return "due"
        return ""
    cols = "".join(f'<section class="ph {s}{" open" if s == "cur" else ""}" data-ph="{t}">'
                   f'<button type="button" class="ph-tab" aria-expanded="{"true" if s == "cur" else "false"}" title="Open {t}">'
                   f'<span class="ph-t">{t}</span>{f"<span class=ph-m>{mark(steps)}</span>" if mark(steps) else ""}</button>'
                   f'<div class="ph-body"><h3><span class="ph-t">{t}</span><span class="ph-loop" title="{e(note)}">{f"⟲ {lp}: " if lp else ""}{e(note)}</span></h3>'
                   f'<ol>{"".join(step(kd, k) for kd, k in steps)}</ol></div></section>'
                   for (t, lp, note, steps), s in zip(phases, states))
    framed = (ROOT / "SPEC.md").exists() and bool(stages(doc))
    brief = f'<a class="ph-brief" href="/doc/{w["brief"] or w["design"]}">{e(w["title"])}</a>' if w else ""
    frame = (f'<span class="ph-fr {"done" if framed else "now"}" title="Done once per project: purpose, README stages, SPEC skeleton, scaffolding">'
             f'<span class="ph-t">Frame</span><span class="ph-m">{"once" if framed else "start with /workbench:frame"}</span></span>')
    return (f'<div class="phases">{frame}{cols}</div>{PHASE_JS}'
            f'<p class="ph-key"><span><span class="you-chip">you</span> marks where you act; click a phase to see its steps.</span>'
            f'{f"<span class=ph-for>This stage: {brief}{others}</span>" if brief else ""}</p>')


def stage_row(doc, w) -> str:
    """The README's stages, each with its closed items; the current work's stage marked."""
    out = []
    for t, its in stages(doc):
        if t == later_heading(doc):
            continue
        head = t.split(":")[0].strip()
        cur = bool(w) and w["title"].startswith(head)
        closed = sum(d for d, _ in its)
        cls = "done" if closed == len(its) else "now" if cur else ""
        name = re.sub(r"\s*\(done\)$", "", t)
        out.append(f'<li class="sr {cls}"><b>{e(head)}</b><span class="sr-t">{e(name.split(":", 1)[1].strip() if ":" in name else name)}</span>'
                   f'<span class="sr-n">{closed} of {len(its)} README items closed</span></li>')
    return f'<ol class="stagerow">{"".join(out)}</ol>' if out else ""


def recent(n=6) -> str:
    """The newest few things: commits and changed docs, newest first."""
    out = []
    log = subprocess.run(["git", "log", f"-{n}", "--format=%ct%x09%h %s"], cwd=ROOT, capture_output=True, text=True).stdout
    for ln in log.splitlines():
        t, _, s = ln.partition("\t")
        out.append((float(t), f'commit <span class="mono">{e(s.split(" ", 1)[0])}</span> {e(s.split(" ", 1)[-1])}'))
    files = [YAML, ROOT / "README.md", ROOT / "SPEC.md", *(p for d in (*STEPS.values(), DOCS / "reviews", DOCS / "notes") for p in d.glob("*.md"))]
    label = {"builds": "build note", "audits": "audit", "briefs": "brief", "designs": "design", "reviews": "review", "notes": "note"}
    for p in files:
        if p.exists():
            kind = label.get(p.parent.name, "")
            href = f"/doc/{rel(p)}" if p.suffix == ".md" else "/cards"
            out.append((p.stat().st_mtime, f'{kind + " " if kind else ""}<a href="{href}">{e(p.stem if kind else p.name)}</a> changed'))
    out.sort(key=lambda x: -x[0])
    return "".join(f'<li><span class="r-ago">{ago(t)}</span><span>{h}</span></li>' for t, h in out[:n])


def view_now(name=None) -> str:
    doc = load()
    ws = work()
    by_id = {d["id"]: d for d in doc["decisions"]}
    w = current_work(ws, name)
    items = todo_items(doc, ws)
    if not live_sessions(ws):                        # the band shows the first actionable item: do not list it twice
        first = next(((t, b) for t, b in items if b), None)
        items = [x for x in items if x is not first]
    lis = "".join(f'<li><div class="w-text">{t}</div><div class="w-btns">{b}</div></li>' for t, b in items[:5])
    waits = f'<ol class="waits">{lis}</ol>' if lis else '<p class="hint">Nothing else waits on you.</p>'
    others = "".join(f'<a class="wsel{" on" if x is w else ""}" href="{wurl(x)}">{e(x["title"].split(":")[0])}</a>' for x in ws) if len(ws) > 1 else ""
    built, n = part_count(w) if w else (0, 0)
    items_ = ""
    if w and (sec := next((t for t, _ in stages(doc) if w["title"].startswith(t.split(":")[0].strip())), None)):
        its = dict(stages(doc))[sec]
        items_ = f'<details class="readme-items"><summary>README items for {e(sec)}: {sum(d for d, _ in its)} of {len(its)} closed</summary>{progress_one(doc, sec)}</details>'
    pipeline = (f'<section class="pipe"><h2>Where the project stands</h2>{stage_row(doc, w)}'
                + f'{flow(doc, ws, w, f" <nav class=wsels>{others}</nav>" if others else "")}</section>')
    parts_ = (f'<section id="parts"><h2>Parts <span class="hint">{built} of {n} built</span></h2>'
              f'<p class="hint">A part is built when the build note ticks every statement the brief sets for it. Open a part for its checklist and the audit that followed it.</p>'
              f'{stage_list(w, by_id)}{items_}</section>') if w and n else ""
    body = (f'<header class="vhead"><h1>Now</h1></header><div class="nowgrid"><div class="nowmain">{band(doc, ws)}{pipeline}'
            f'<section><h2>Waits on you</h2>{waits}</section>{parts_}'
            f'<section><h2>Recent</h2><ul class="recent">{recent()}</ul></section></div>{side_map(doc, by_id, ws)}</div>')
    return shell("now", "Now", body, NOW_JS + MAP_JS + BUILD_JS, doc, ws)


# ---- Build


def progress_one(doc, title) -> str:
    items = dict(stages(doc)).get(title, [])
    states = stage_states(title, items)
    lab = {"audited": " (built, audited)", "built": " (built, not yet audited)"}
    lis = "".join(f'<li class="{"done" if s == "closed" else s}">{e(x)}<span class="hint">{lab.get(s, "")}</span></li>' for (_, x), s in zip(items, states))
    return f'<ul class="items">{lis}</ul><p class="hint">An item is ticked when its work closes (/spec).</p>'


# ---- Cards

def pipeline_nav(doc) -> str:
    groups = doc.get("groups") or []
    T = trails_cached(doc)
    cnt = lambda g: sum(d.get("group") == g["id"] for d in doc["decisions"])
    find = lambda g: sum(bool(T.get(d["id"], {}).get("audit")) for d in doc["decisions"] if d.get("group") == g["id"])
    def row(g, cls=""):
        f = find(g)
        return (f'<a class="pn-row {cls}" href="#fam-{e(g.get("prefix", ""))}" data-fam="{e(g.get("prefix", ""))}"><span class="sm-l">{e(g.get("prefix", ""))}</span>'
                f'<span class="pn-t">{e(g["title"])}</span><span class="pn-n">{cnt(g)}' + (f'<i title="{f} card(s) with audit findings"></i>' if f else "") + '</span></a>')
    across = [g for g in groups if g.get("across")]
    joins = {g["into"]: g for g in groups if g.get("into")}
    flow = [g for g in groups if not g.get("across") and not g.get("into")]
    out = [row(g, "across") for g in across]
    for i, g in enumerate(flow):
        if (j := joins.get(g["id"])):
            out.append(row(j, "join") + '<span class="pn-edge join"></span>')
        out.append(row(g))
        if i < len(flow) - 1:
            out.append(f'<span class="pn-edge" title="{e(g.get("makes", ""))}"></span>')
    return f'<nav class="pipenav" aria-label="Card families">{"".join(out)}</nav>'


def view_cards() -> str:
    doc = load()
    ws = work()
    T = trails_cached(doc)
    cards = doc["decisions"]
    now_ids = set()
    if (w := current_work(ws)) and w.get("brief") and w.get("build"):
        k = next_part((ROOT / w["build"]).read_text(encoding="utf-8"))
        now_ids = set(part_cards((ROOT / w["brief"]).read_text(encoding="utf-8")).get(k or 0, []))
    open_ = [d for d in cards if d.get("status", "open") in ("open", "draft")]
    board_html, board_js = board(doc) if open_ else ("", "")
    board_html = re.sub(r'<section id="decided">.*?</section>', "", board_html, flags=re.S)
    def row(d):
        i = d["id"]
        t = T.get(i, {})
        nf = len(t.get("audit", []))
        ps = sorted({k for _, k, _ in t.get("parts", [])})
        choice = plain(str(d.get("choice", "") or ""))
        flags = " ".join(x for x in ("has-find" if nf else "", "in-now" if i in now_ids else "", d.get("status", "open")) if x)
        meta = " · ".join(x for x in ((f"part {', '.join(map(str, ps))}" if ps else ""), (f"{nf} finding{'s' if nf != 1 else ''}" if nf else "")) if x)
        return (f'<details class="crow {flags}" id="{i}" data-row="{i}"><summary><b class="cidm">{i}</b><span class="c-t">{e(plain(d["title"]))}'
                + (f'<span class="c-ch">{e(choice[:140])}{"…" if len(choice) > 140 else ""}</span>' if choice else "")
                + f'</span><span class="c-meta">{meta}{" · being built" if i in now_ids else ""}</span></summary><div class="cbody" data-fill="{i}"></div></details>')
    secs = []
    for g in doc.get("groups") or [dict(id=None, title="Cards", prefix="")]:
        ds = [d for d in cards if g["id"] is None or d.get("group") == g["id"]]
        if ds:
            secs.append(f'<section class="famsec" id="fam-{e(g.get("prefix", ""))}"><h2><span class="sm-l">{e(g.get("prefix", ""))}</span>{e(g["title"])}'
                        f'<span class="hint">{len(ds)} cards{": gives " + e(g["makes"]) if g.get("makes") else ""}</span></h2>'
                        f'<p class="sec-lede">{e(plain(g.get("lede", "")))}</p><div class="crows">{"".join(row(d) for d in ds)}</div></section>')
    nd = sum(d.get("status") == "decided" for d in cards)
    filt = ('<div class="cfilt" role="group" aria-label="Filter"><button type="button" class="btn on" data-cf="">All</button>'
            '<button type="button" class="btn" data-cf="has-find">Has findings</button><button type="button" class="btn" data-cf="in-now">In the part being built</button>'
            '<button type="button" class="btn" data-cf="open">Open</button></div>')
    openq = (f'<section class="openq"><h2>Open questions</h2><div data-tab="decisions">{board_html}</div></section>' if open_
             else '<p class="hint openq-none">No open questions: every card is decided.</p>')
    body = (f'<header class="vhead"><h1>Cards</h1><span class="hint">{nd} decided, {len(open_)} open</span>{filt}</header>'
            f'{openq}<div class="cardsgrid">{pipeline_nav(doc)}<div class="cardlist">{"".join(secs)}</div></div>')
    return shell("cards", "Cards", body, board_js + (KATEX_JS if open_ else "") + CARDS_JS, doc, ws)


# ---- Library

def doc_title(p: Path) -> str:
    try:
        if p.suffix == ".html":
            m = re.search(r"<title>(.*?)</title>", p.read_text(encoding="utf-8")[:5000], re.S | re.I)
            return html.unescape(m[1].strip()) if m else p.stem.replace("-", " ")
        for ln in p.read_text(encoding="utf-8").splitlines()[:15]:
            if ln.startswith("# "):
                return ln[2:].strip()
    except OSError:
        pass
    return p.stem.replace("_", " ")


def first_sentence(p: Path) -> str:
    for ln in p.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s and not s.startswith(("#", "|", "-", "*", ">", "<", "\x60")) and len(s) > 30:
            sents = [x for x in re.split(r"(?<=[.!?])\s", re.sub(r"[*\x60]", "", s)) if len(x) > 25]
            if sents:
                return sents[0][:160]
    return ""


def view_library() -> str:
    doc = load()
    ws = work()
    st = {}
    for w in ws:
        for k in ("design", "brief", "build", "audit"):
            if w.get(k):
                st[w[k]] = {"design": "briefed" if w["brief"] else "", "brief": "approved" if w["approved"] else "to approve",
                            "build": "built" if part_count(w)[0] == part_count(w)[1] else f"{part_count(w)[0]}/{part_count(w)[1]} parts",
                            "audit": "fixed" if all(audit_stats(d)["cls"] == "ok" for d in audit_data(w).values()) else "fixes open"}[k]
    ex = explains(doc)
    def chips(p: Path) -> str:
        ids = ex.get(p.name, [])
        return f'<span class="l-cards">explains {" ".join(f"<a class={chr(34)}chip{chr(34)} href={chr(34)}/cards?c={i}{chr(34)}>{i}</a>" for i in ids)}</span>' if ids else ""
    def line(p: Path, note=False):
        r = rel(p)
        s = st.get(r, "")
        extra = (chips(p) + (f'<span class="l-1">{e(first_sentence(p))}</span>' if p.suffix == ".md" else "")) if note else ""
        name = f"{p.name}: {doc_title(p)}" if p.parent == ROOT else doc_title(p)
        return (f'<li><a href="/doc/{r}" title="{e(r)}">{e(name)}</a>{f"<span class=lst>{s}</span>" if s else ""}'
                f'<span class="r-ago">{ago(p.stat().st_mtime)}</span>{extra}</li>')
    md = lambda d: sorted((DOCS / d).glob("*.md"), key=lambda p: -p.stat().st_mtime) if (DOCS / d).exists() else []
    groups = [("Decide", [p for p in sorted(DOCS.glob("*.md"))], "the decisions and what they rest on; the cards themselves are in Cards"),
              ("Design", md("designs"), "the software plan for decided cards"),
              ("Brief", md("briefs"), "what a build does, part by part; you approve it"),
              ("Build", md("builds"), "the build notes: ticks, status, what changed"),
              ("Audit", md("audits"), "independent checks against brief and design"),
              ("Reviews", md("reviews"), ""),
              ("Spec", [p for p in (ROOT / "SPEC.md", ROOT / "README.md", ROOT / "CLAUDE.md") if p.exists()], "what the project is and how to work in it")]
    out = []
    for title, ps, lede in groups:
        if ps:
            out.append(f'<section class="libsec"><h2>{title}</h2>{f"<p class=sec-lede>{lede}</p>" if lede else ""}<ul class="lib">{"".join(line(p) for p in ps)}</ul></section>')
    notes = sorted([*(DOCS / "notes").glob("*.md"), *(DOCS / "notes").glob("*.html")], key=lambda p: -p.stat().st_mtime) if (DOCS / "notes").exists() else []
    if notes:
        out.append(f'<section class="libsec"><h2>Explainers and notes</h2><p class="sec-lede">research pages, with the cards each one explains</p><ul class="lib notes">{"".join(line(p, True) for p in notes)}</ul></section>')
    pages = sorted((ROOT / "reports").glob("*.html"), key=lambda p: -p.stat().st_mtime)
    if pages:
        lis = "".join(f'<li><a href="/{p.name}">{e(p.stem.replace("_", " "))}</a><span class="r-ago">{ago(p.stat().st_mtime)}</span>{chips(p)}</li>' for p in pages)
        out.append(f'<section class="libsec"><h2>Pages</h2><p class="sec-lede">the project\'s built HTML pages</p><ul class="lib">{lis}</ul></section>')
    body = f'<header class="vhead"><h1>Library</h1>{housekeeping(doc)}</header><div class="libgrid">{"".join(out)}</div>'
    return shell("library", "Library", body, "", doc, ws)


# ---- /doc/ pages: the spine strip

def spine(path: Path, ws, by_id) -> str:
    r = rel(path)
    keys = ("design", "brief", "build", "audit", "thread", "audit_thread")
    w = next((w for w in ws if r in {w.get(k) for k in keys}), None)
    if not w:
        kind = path.parent.name if path.parent != ROOT else ""
        return f'<nav class="spine"><a href="/library">Library</a><span class="sp-sep">›</span><span>{e(r)}</span></nav>'
    me = next(k for k in keys if w.get(k) == r)
    names = {"design": "design", "brief": "brief", "build": "build note", "audit": "audit", "thread": "comments", "audit_thread": "audit comments"}
    files = "".join((f'<b>{names[k]}</b>' if k == me else f'<a href="/doc/{w[k]}">{names[k]}</a>') for k in keys[:4] if w.get(k))
    built, n = part_count(w)
    ps = "".join(f'<a class="sp-part{" done" if k <= built else ""}" href="{wurl(w, f"part-{k}")}">{k}</a>' for k in range(1, n + 1))
    cards = "".join(f'<a class="cid sp-c" href="/cards?c={i}" data-card="{i}" title="{e(plain(by_id[i]["title"]))}">{i}</a>' for i in w["ids"] if i in by_id)
    ad = audit_data(w)
    finds = ""
    if ad:
        k = max(ad)
        fs, _, _, fx, picked = ad[k]
        finds = "".join(f'<a class="sp-f {f["sev"]}{" fixed" if fx.get(f["label"], (False,))[0] else ""}" href="{wurl(w, f["label"])}">{f["label"]}</a>' for f in fs)
    status = {"brief": "approved" if w["approved"] else "waits for approval", "build": f"{built} of {n} parts built"}.get(me, "")
    return (f'<nav class="spine" aria-label="Where this file sits"><div class="sp-1"><a href="{wurl(w)}">{e(w["title"])}</a>'
            f'<span class="sp-files">{files}</span>{f"<span class=sp-st>{status}</span>" if status else ""}</div>'
            f'<div class="sp-2">{f"<span class=sp-l>parts</span>{ps}" if ps else ""}'
            + (f'<span class="sp-l">cards</span><span class="sp-cards">{cards}</span>' if cards else "")
            + (f'<span class="sp-l">latest audit</span>{finds}' if finds else "") + '</div></nav>')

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


def panel_js(doc) -> str:
    """The card panel: click any card id on the page and its trail opens on the right; the page stays put."""
    data = json.dumps({k: v for k, v in trails_cached(doc).items() if not k.startswith("_")}).replace("</", "<\\/")
    return f"<aside id=\"cardpanel\" hidden aria-label=\"Card\"></aside><script>const TRAILS = {data};\n{PANEL_JS}</script>"


PANEL_JS = r"""
(() => {
const P = document.getElementById("cardpanel"), esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;");
const sec = (h, body) => body ? '<section><h4>' + h + '</h4>' + body + '</section>' : "";
const link = id => TRAILS[id] ? '<a class="cid" href="/cards?c=' + id + '" data-card="' + id + '">' + id + '</a> <span class="pt-t">' + esc(TRAILS[id].title) + '</span>' : esc(id);
const stem = p => p.split("/").pop().replace(/\.md$/, "");
const math = el => { if (self.renderMathInElement) renderMathInElement(el, {delimiters: [{left: "\\(", right: "\\)", display: false}, {left: "$", right: "$", display: false}], throwOnError: false}); };
function render(id) {
  const t = TRAILS[id]; if (!t) return "";
  const code = t.code.map(([f, s]) => '<li><code>' + esc(f) + '</code> ' + s.map(x => '<span class="sym">' + esc(x) + '</span>').filter(x => !x.includes(">module<")).join(" ") + '</li>').join("");
  const tests = t.tests.map(f => '<li><code>' + esc(f) + '</code></li>').join("");
  const parts = t.parts.map(([w, k, s]) => '<li>' + esc(w.split(":")[0]) + ', part ' + k + ' <span class="pst ' + (s.startsWith("done") ? "ok" : "") + '">' + esc(s) + '</span></li>').join("");
  const aud = t.audit.map(a => '<li class="sev-' + a.sev + '"><a href="/?w=' + encodeURIComponent(stem(a.audit)) + '#a' + a.part + '-' + esc(a.label) + '"><b>' + esc(a.label) + '</b></a> ' + esc(a.summary) +
    ' <span class="hint">(after part ' + a.part + (a.how !== "named" ? ", " + esc(a.how) : "") + ')</span></li>').join("");
  const later = t.later.map(([d, x]) => '<li class="' + (d ? "done" : "") + '">' + esc(x) + '</li>').join("");
  const dep = t.depends.map(x => '<li>' + link(x) + '</li>').join(""), by = t.by.map(x => '<li>' + link(x) + '</li>').join("");
  const findings = sec("Audit findings", aud && '<ul class="aud">' + aud + '</ul>');
  return (t.choice ? '<p class="pchoice"><b>Choice.</b> ' + esc(t.choice) + '</p>' : "") + (t.why ? '<p class="pwhy">' + esc(t.why) + '</p>' : "") +
    ((t.explain || []).length ? '<p class="explain">' + t.explain.map(([x, u]) => '<a class="btn" href="' + esc(u) + '">Read the explainer: ' + esc(x) + '</a>').join("") + '</p>' : "") +
    findings + sec("Built in", code && '<ul>' + code + '</ul>') + sec("Tested by", tests && '<ul>' + tests + '</ul>') +
    sec("Part", parts && '<ul>' + parts + '</ul>') + sec("Revisit", later && '<ul class="later">' + later + '</ul>') +
    sec("Depends on", dep && '<ul>' + dep + '</ul>') + sec("Built on by", by && '<ul>' + by + '</ul>') +
    (!code && !tests && t.status === "decided" ? '<p class="hint">No code cites this card yet.</p>' : "");
}
function fillRow(row) {
  const b = row.querySelector(".cbody"); if (!b || b.dataset.done) return;
  b.innerHTML = render(row.dataset.row); b.dataset.done = "1"; math(b);
}
const url = id => { const u = new URL(location.href); if (id) u.searchParams.set("c", id); else u.searchParams.delete("c"); u.searchParams.delete("card"); u.hash = ""; return u; };
function show(id, push) {
  const row = document.querySelector('.crow[data-row="' + id + '"]');
  if (row) {
    row.hidden = false; row.closest("section").hidden = false; row.open = true; fillRow(row);
    row.scrollIntoView({block: "start"}); row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 1600);
    if (push) history.pushState({c: id}, "", url(id));
    return true;
  }
  const t = TRAILS[id]; if (!t) return false;
  P.innerHTML = '<header><span class="pid">' + id + '</span><span class="pstat ' + esc(t.status) + '">' + esc(t.status) + '</span>' +
    '<button type="button" class="pclose" aria-label="Close">×</button></header><h3>' + esc(t.title) + '</h3>' + render(id) +
    '<p class="pfoot"><a href="/cards?c=' + id + '">Open in Cards</a></p>';
  P.hidden = false; P.scrollTop = 0; document.body.classList.add("panel-open"); math(P);
  P.querySelector(".pclose").onclick = close;
  if (push) history.pushState({c: id}, "", url(id));
  return true;
}
function hide() { P.hidden = true; document.body.classList.remove("panel-open"); }
function close() {
  if (P.hidden) return;
  if (history.state && history.state.c) history.back(); else { hide(); history.replaceState(null, "", url(null)); }
}
addEventListener("popstate", () => { const c = new URLSearchParams(location.search).get("c"); if (c) show(c, false); else hide(); });
document.addEventListener("click", ev => {
  if (ev.target.closest(".pfoot a")) return;
  const a = ev.target.closest("a.cid,[data-card]"); if (!a || ev.metaKey || ev.ctrlKey || a.classList.contains("demo")) return;
  const id = a.dataset.card || new URL(a.href, location.href).searchParams.get("c");
  if (id && show(id, true)) ev.preventDefault();
}, true);
addEventListener("keydown", ev => { if (ev.key === "Escape") { if (!P.hidden) close(); const d = document.getElementById("drawer"); if (d && !d.hidden) d.hidden = true; } });
const q = new URLSearchParams(location.search); const c0 = q.get("c") || q.get("card"); if (c0) requestAnimationFrame(() => show(c0, false));
self.openCard = id => show(id, true); self.fillRow = fillRow;
})();
"""

COMMON_JS = r"""<script>
const toast = m => { const t = document.getElementById("toast"); t.textContent = m; t.classList.add("on"); setTimeout(() => t.classList.remove("on"), 7000); };
const post = async (url, body) => { const r = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}); return [r.ok, await r.text()]; };
document.querySelectorAll("[data-launch]").forEach(b => b.addEventListener("click", async () => {
  const a = b.dataset.launch, inp = document.getElementById("arg-" + a), arg = b.dataset.arg || (inp ? inp.value.trim() : "");
  if ((a === "scope" || a === "research") && !arg) { document.getElementById("drawer").hidden = false; inp.focus(); toast(a === "scope" ? "Type the area to scope first." : "Type the card ids first."); return; }
  const [ok, msg] = await post("/launch", {action: a, arg}); toast(ok ? msg : "Could not launch: " + msg);
}));
document.querySelectorAll("[data-approve]").forEach(b => b.addEventListener("click", async () => {
  if (!confirm("Approve this brief? A build session can then start from it.")) return;
  const [ok, msg] = await post("/approve", {path: b.dataset.approve}); toast(ok ? "Approved." : msg);
}));
document.querySelectorAll("[data-drawer]").forEach(b => b.addEventListener("click", () => {
  const d = document.getElementById("drawer"); d.hidden = !d.hidden; if (!d.hidden) d.querySelector("button,input,select").focus();
}));
let key, stale = false;
const busy = () => document.querySelector("dialog[open]") || !document.getElementById("drawer").hidden || /^(TEXTAREA|INPUT|SELECT)$/.test((document.activeElement || {}).tagName || "");
if (!document.getElementById("doc")) setInterval(async () => {
  try { const k = await (await fetch("/state", {cache: "no-store"})).text(); if (key && k !== key) stale = true; key = k; } catch (e) {}
  if (stale && !busy()) { sessionStorage.setItem("wb-y:" + location.pathname, scrollY); saveOpen(); location.reload(); }
}, 2000);
const ago = s => s == null ? "" : s < 60 ? s + "s ago" : Math.round(s / 60) + " min ago";
async function live() {
  for (const el of document.querySelectorAll(".live")) {
    try {
      const d = await (await fetch("/pulse?b=" + encodeURIComponent(el.dataset.brief) + "&a=" + el.dataset.action, {cache: "no-store"})).json();
      const w = el.querySelector(".l-what");
      w.textContent = d.said ? d.said : d.what ? d.what.split(": ").slice(1).join(": ").slice(0, 70) : "waiting for its first step";

      el.querySelector(".l-bar i").style.width = (d.total ? 100 * d.done / d.total : 0) + "%";
      el.querySelector(".l-n").textContent = d.total ? d.title.split(":")[0] + ": " + d.done + "/" + d.total + " ticked" : d.title;
      el.querySelector(".l-last").textContent = [d.since != null ? ago(d.since) : "", d.tests ? "tests: " + d.tests + (d.tests_since != null ? " (" + ago(d.tests_since) + ")" : "") : ""].filter(Boolean).join(" · ");
      el.classList.toggle("active", d.since != null && d.since < 60);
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
// an automatic reload (a session wrote a file) keeps which parts, audits and findings you had open
const dkey = d => d.id || (d.classList.contains("ffull") && d.closest("li[id]") ? "ff:" + d.closest("li[id]").id : "");
function saveOpen() {
  const s = {}; document.querySelectorAll("details").forEach(d => { const k = dkey(d); if (k) s[k] = d.open; });
  sessionStorage.setItem("wb-open:" + location.pathname, JSON.stringify(s));
}
{ const s = JSON.parse(sessionStorage.getItem("wb-open:" + location.pathname) || "null");
  if (s) { document.querySelectorAll("details").forEach(d => { const k = dkey(d); if (k in s) d.open = s[k]; }); sessionStorage.removeItem("wb-open:" + location.pathname); } }
const yk = "wb-y:" + location.pathname;
if (sessionStorage.getItem(yk)) { scrollTo(0, +sessionStorage.getItem(yk)); sessionStorage.removeItem(yk); }
</script>"""

NOW_JS = r"""<script>
// old links: /#decisions is now /cards, /#P2 opens the card
// a hash naming something on this page (a finding H1, a part) stays here
const _oldHash = () => { if (!location.hash) return; const h = decodeURIComponent(location.hash.slice(1));
  if (document.getElementById(h)) return;
  if (h === "decisions") location.replace("/cards"); else if (/^[A-Z]\d{1,2}$/.test(h)) location.replace("/cards?c=" + h); };
document.readyState === "loading" ? addEventListener("DOMContentLoaded", _oldHash) : _oldHash();
</script>"""

BUILD_JS = r"""<script>
(() => {
  const go = () => {
    const h = decodeURIComponent(location.hash.slice(1)); if (!h) return;
    const el = document.getElementById(h); if (!el) return;
    const li = el.closest("li.f");
    for (let p = el; p; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true;
    if (li) { const d = li.querySelector("details.ffull"); if (d) d.open = true; li.classList.add("flash"); setTimeout(() => li.classList.remove("flash"), 1600); }
    requestAnimationFrame(() => (li || el).scrollIntoView({block: li ? "center" : "start"}));
  };
  addEventListener("hashchange", go); go();
})();
</script>"""

KATEX_LIB = r"""<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>"""

CARDS_JS = KATEX_LIB + r"""<script>
(() => {
  document.querySelectorAll(".crow").forEach(r => r.addEventListener("toggle", () => {
    if (!r.open) return; self.fillRow(r);
    const u = new URL(location.href); u.searchParams.set("c", r.dataset.row); u.hash = ""; history.replaceState({c: r.dataset.row}, "", u);
  }));
  document.querySelectorAll("[data-cf]").forEach(b => b.addEventListener("click", () => {
    document.querySelectorAll("[data-cf]").forEach(x => x.classList.toggle("on", x === b));
    const f = b.dataset.cf;
    document.querySelectorAll(".famsec").forEach(s => {
      let any = false;
      s.querySelectorAll(".crow").forEach(r => { const ok = !f || r.classList.contains(f); r.hidden = !ok; any = any || ok; });
      s.hidden = !any;
    });
  }));
  const rows = [...document.querySelectorAll(".pn-row")];
  const io = new IntersectionObserver(es => es.forEach(en => { if (en.isIntersecting) {
    const f = en.target.id.slice(4); rows.forEach(r => r.classList.toggle("on", r.dataset.fam === f)); } }), {rootMargin: "-20% 0px -70% 0px"});
  document.querySelectorAll(".famsec").forEach(s => io.observe(s));
})();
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
  span.innerHTML = n.data.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/(?<![§\w.])([A-Z]\d{1,2})\b/g, (m, id) => known.has(id) ? '<a class="cid" href="/cards?c=' + id + '" data-card="' + id + '">' + id + "</a>" : m);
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
    doc, ws = load(), work()
    by_id = {d["id"]: d for d in doc["decisions"]}
    body = (f'{spine(path, ws, by_id)}<p class="doc-upd hint">{e(rel(path))} · updated {ago(path.stat().st_mtime)}</p>'
            f'<article class="doc" id="doc"></article>{comment_box(path)}<script id="src" type="text/plain">{src}</script><script>const CARD_IDS = {ids};</script>')
    return shell("library", path.name, body, DOC_JS, doc, ws)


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
            qs = urllib.parse.parse_qs(self.path.partition("?")[2])
            if path in ("/", "/index.html"):
                return self.reply(view_now(qs.get("w", [None])[0]).encode(), head=head)
            if path == "/build":                     # the old Build view lives on Now
                self.send_response(302)
                self.send_header("Location", "/" + (f"?w={urllib.parse.quote(qs['w'][0])}" if qs.get("w") else ""))
                self.end_headers()
                return
            if path == "/cards":
                return self.reply(view_cards().encode(), head=head)
            if path == "/library":
                return self.reply(view_library().encode(), head=head)
            if path == "/pulse" and is_brief(q := urllib.parse.parse_qs(self.path.partition("?")[2]).get("b", [""])[0]):
                a = "fix" if "a=fix" in self.path else "build"
                return self.reply(json.dumps(pulse_data(q, a)).encode(), "application/json", head=head)
            if path == "/state":
                return self.reply(state_key().encode(), "text/plain", head=head)
            if path.startswith("/doc/") and (p := self.inside(path[5:], {".html"})) and p.is_relative_to(DOCS):
                return self.reply(p.read_bytes(), mtime=p.stat().st_mtime, head=head)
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
