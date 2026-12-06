#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""workbench: a local dashboard for the decide -> design -> brief -> build -> audit -> spec loop.

Run from a project root:   workbench [--port 8765] [--env KEY=VALUE ...]
Check the decision docs:   workbench check
Scaffold a project:        workbench init      (creates only what is missing)

Move an old project:       workbench migrate [--dry-run]   (docs/ -> workbench/)

Reads the repo on every request and writes only to .workbench/ (board inbox, comments on briefs, launch scripts) and
to a brief when you press Approve. Conventions (all paths relative to the project root):

  The workbench's own files, all under one root folder (board.root in the decisions file, default "workbench";
  a project made before the root existed keeps working with docs/decisions.yaml and root "docs"):
    <root>/decisions.yaml                 the decision cards (board, groups, decisions)
    <root>/designs|briefs|builds|audits/  one file name per piece of work across all four
    <root>/reviews/                       reviews of designs
    <root>/notes/                         explainers (markdown or self-contained HTML), rendered at /doc/<path>
    <root>/charter.md                     purpose, users, non-goals (written by /workbench:frame)
  The project's own files, outside the root:
    README.md                           ### sections with - [ ] items are progress; the "## <later>" list is deferred work
    SPEC.md                             what is built; cites decided cards
    reports/*.html                      pages the project's code produces (board.reports), served as they are
    docs/map.html                       the project's map (board.map), shown under Documents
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
import api                                      # JSON for the front end, beside this file
from build_pulse import NUDGE_MIN                  # the hook beside this file; one number for hook and countdown

import yaml

HERE = Path(__file__).resolve().parent
def find_root() -> Path:
    """The project root: the nearest directory, from here upward, holding a decisions file or .git (else here)."""
    here = Path.cwd()
    for d in (here, *here.parents):
        if (d / ".git").exists() or any((d / n / "decisions.yaml").is_file() for n in ("workbench", "docs")) \
                or any(p.is_file() for p in d.glob("*/decisions.yaml")):
            return d
    return here


ROOT = find_root()
DEFAULT_ROOT, LEGACY_ROOT = "workbench", "docs"
WB_ITEMS = ("decisions.yaml", "charter.md", "designs", "briefs", "builds", "audits", "reviews", "notes")  # what lives under the root
STATE = ROOT / ".workbench"
INBOX = STATE / "inbox.md"
COMMENTS = STATE / "comments"                          # one thread per brief: your comments, the revise session's replies
ID = re.compile(r"(?<![§\w.])([A-Z]\d{1,2})\b")
SAFE_ARG = re.compile(r"[\w .,:/'?()+=-]{0,400}")
PORT, ENV, AGENT = 8765, {}, None

# ---------------------------------------------------------------- reading the repo

def load() -> dict:
    doc = yaml.load(YAML.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if YAML.exists() else None
    doc = doc if isinstance(doc, dict) else {}
    for k, v in (("board", {}), ("groups", []), ("decisions", [])):
        doc[k] = doc.get(k) or v                        # an empty key (None) counts as missing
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


BOARD_KEY = re.compile(r"^board:[^\n]*\n((?:[ \t]+[^\n]*\n|[ \t]*\n)*)", re.M)


def board_key(y: Path, key: str) -> str | None:
    """One scalar under board: in a decisions file, read without parsing the whole (large) file."""
    try:
        m = BOARD_KEY.search(y.read_text(encoding="utf-8"))
    except OSError:
        return None
    k = m and re.search(rf"^[ \t]+{key}:[ \t]*['\"]?([^'\"#\n]*?)['\"]?[ \t]*(?:#.*)?$", m[1], re.M)
    return k[1].strip() or None if k else None


def find_yaml() -> Path | None:
    """The decisions file: workbench/decisions.yaml, else docs/decisions.yaml (the old layout), else a top-level
    <dir>/decisions.yaml whose board.root names that dir (a project that chose its own root)."""
    for c in (ROOT / DEFAULT_ROOT / "decisions.yaml", ROOT / LEGACY_ROOT / "decisions.yaml"):
        if c.is_file():
            return c
    for c in sorted(ROOT.glob("*/decisions.yaml")):
        if not c.parent.name.startswith(".") and board_key(c, "root") == c.parent.name:
            return c
    return None


def locate() -> None:
    """Set the workbench root and the paths under it. Run at start and on every request, so a migrate is seen live.
    The root is board.root in the decisions file, else the folder that holds it; with no decisions file, "workbench"."""
    global WB, YAML, STEPS
    y = find_yaml()
    WB = ROOT / ((board_key(y, "root") if y else None) or (y.parent.relative_to(ROOT).as_posix() if y else DEFAULT_ROOT))
    YAML = y or WB / "decisions.yaml"
    STEPS = {k: WB / k for k in ("designs", "briefs", "builds", "audits")}


def wbrel() -> str:
    """The root as written in paths and messages: "workbench" (or "docs" in an old project)."""
    return rel(WB)


def reports_dir() -> Path:
    """Where the project's own generated pages live: board.reports, default reports/."""
    return ROOT / ((board_key(YAML, "reports") if YAML.exists() else None) or "reports")


locate()


def ago(t: float) -> str:
    s = datetime.now().timestamp() - t
    return ("just now" if s < 90 else f"{s / 60:.0f} min ago" if s < 5400 else
            f"{s / 3600:.0f} h ago" if s < 129600 else f"{s / 86400:.0f} days ago")


def texty(t) -> str:
    """Like plain(), but keeps \\( \\) so the page can render the maths."""
    return html.unescape(re.sub(r"<[^>]+>", "", str(t)))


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
        elif cur is not None and (m := re.match(r"\s*- \[([ xX~])\] (.*)", ln)):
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



# ---------------------------------------------------------------- the build workflow
# Formats the /brief, /build and /audit skills write:
#   brief       "## Part k: title" (one build session each; no parts = one part); "Audits after parts: 2, 6" (the last
#               part is always audited); "## Needs a card before its part" with a table that has Part and Card columns
#   build note  "## Part k" sections with - [ ] / - [x] statements and a Status: line; "Next part: k of n" until complete
#   audit       "## Audit after part k", one section per audit

CARD = re.compile(r"(?<![§\w.])([A-Z]\d{1,2})\b(?!\.\d)")
CARD_RANGE = re.compile(r"(?<![§\w.])([A-Z])(\d{1,2})\s*(?:to|-|–)\s*\1?(\d{1,2})\b")


def card_ids(text: str) -> list[str]:
    """Card ids in a line, with ranges ('S1 to S6', 'S1-S6') spelled out."""
    text = CARD_RANGE.sub(lambda m: ", ".join(f"{m[1]}{i}" for i in range(int(m[2]), int(m[3]) + 1)), text)
    return list(dict.fromkeys(CARD.findall(text)))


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
            return re.findall(r"^- \[[ xX~]\] (.+)$", m[2], re.M)
    return re.findall(r"^- \[[ xX~]\] (.+)$", readme, re.M)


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
    return {k: [t != " " for t in re.findall(r"^\s*- \[([ xX~])\]", s, re.M)] for k, s in secs.items()}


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


# ---------------------------------------------------------------- reading the repo for the dashboard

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
    """Every finding in <root>/audits/*.md: its audit, severity, label, summary, and the cards it names or whose code it points at."""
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
                    out.append(dict(audit=rel(a), part=int(sec[1]), sev=cur["sev"], label=cur["label"], alt=cur["alt"], num=cur["num"], summary=cur["summary"], body=cur["text"], cards=sorted(direct), via=via))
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
                    num = int(m[1]) if m[1] else None
                    alt = f"{sev[0].upper()}{rank[sev]}"                  # letter + count within the severity
                    label = m[3] or (f"{sev[0].upper()}{num}" if num else alt)   # an older numbered list: letter + item number
                    summ = re.sub(r"[`*]", "", m[2] or m[4]).strip().rstrip(".")
                    cur = dict(sev=sev, label=label, alt=alt, num=num, summary=summ, text=ln[m.end():])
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


def choice_text(d) -> str:
    """The choice in words: a bare option key ('d') becomes 'd: <that option's label>'."""
    ch = plain(str(d.get("choice", "") or "")).strip()
    opt = next((o for o in d.get("options") or [] if str(o.get("key")) == ch), None)
    return f'{ch}: {plain(opt.get("label", ""))}' if opt else ch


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
        T[d["id"]] = dict(title=plain(d["title"]), status=d.get("status", "open"), choice=choice_text(d),
                          question=texty(d.get("question", "")), rec_why=texty(d.get("rec_why", "")),
                          options=[[str(o.get("key", "")), str(o.get("label", "")), str(o.get("what", ""))] for o in d.get("options") or []], rec=str(d.get("rec", "")),
                          why=texty(d.get("why", "")), depends=d.get("depends", []), by=[],
                          code=[[f, s] for f, s in cs.items() if not is_test(f)], tests=sorted(f for f in cs if is_test(f)),
                          parts=[], audit=[], later=[], explain=[[plain(t), u] for t, u in card_links(d) if is_explainer(u)])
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
    allf = audit_findings(ids, cites)
    for w in work():
        if w.get("audit"):
            audit_data(w, allf, doc)                      # sets each finding's outcome
    for f in allf:
        for c in f["cards"]:
            T[c]["audit"].append(dict(f, how="named"))
        for c, k in f["via"].items():
            T[c]["audit"].append(dict(f, how=f"via {k}"))
    later = next((items for t, items in stages(doc) if t == later_heading(doc)), [])
    for done, text in later:
        for c in set(CARD.findall(text)) & ids:
            T[c]["later"].append([bool(done), text[:160]])
    for t in T.values():
        t["audit"] = [{k: a.get(k, "") for k in ("audit", "part", "sev", "label", "summary", "how", "o", "defer")} for a in t["audit"]]
    T["_findings"] = allf
    return T


def part_cards(brief: str) -> dict[int, list[str]]:
    """Part -> card ids, from the '**Cards:**' line of each '## Part k' section and the 'Needs a card' table."""
    out: dict[int, list[str]] = {}
    for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", brief, re.M | re.S):
        if (c := re.search(r"^\*{0,2}Cards?:?\*{0,2}:?\s*(.+)$", m[2], re.M)):
            out[int(m[1])] = card_ids(c[1])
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


# ---------------------------------------------------------------- the audit and its fixes

SEV = {"high": "H", "medium": "M", "low": "L", "info": "I"}


def fixes(note: str, k: int) -> tuple[str, list[dict]]:
    """The build note's '## Fixes after part k' (fix.md): its Status line, and one entry per finding id it names, in
    order: {label, done, text, detail}. A line is '- [x] M2 -> change -> test' (ticked or not; without a box it is done
    once it has an arrow), '- **M2** (gist) -> change -> test', several '**L7** -> ...' on one line, or
    '- [x] M6 -> deferred <id> -> why'. Indented lines under an entry are its detail."""
    m = re.search(rf"^## Fixes after part {k}\b[^\n]*\n(.*?)(?=^## |\Z)", note or "", re.M | re.S)
    if not m:
        return "", []
    st = re.search(r"^Status:\s*(.+)$", m[1], re.M)
    out = []
    for ln in m[1].splitlines():
        x = re.match(r"- (?:\[([ xX~])\] )?(.*)", ln)
        if not x:
            if out and ln.startswith((" ", "\t")) and ln.strip():
                out[-1]["detail"].append(ln)
            continue
        body = x[2].strip()
        cuts = [(c.start(), c.end(), c[1]) for c in re.finditer(r"\*\*([HMLI]\d+)\*\*", body)
                if c.start() == 0 or re.search(r"[.;]\s*$", body[:c.start()])]
        if not cuts and (c := re.match(r"\**([HMLI]\d+)\b\**[:.]?", body)):
            cuts = [(0, c.end(), c[1])]
        for i, (a, b, lab) in enumerate(cuts):
            text = body[b:cuts[i + 1][0] if i + 1 < len(cuts) else len(body)].strip().lstrip(":.").strip()
            out.append(dict(label=lab, done=(x[1] or " ") != " " or (x[1] is None and "->" in text), text=text, detail=[]))
    return (st[1].replace("**", "") if st else ""), out


def picks(section: str) -> set[str] | None:
    """Ids the user picked in an audit's '## User picks' ({'*'} for all of them); None before picks. The format
    (revise/audit.md) is 'Picked: H1, M2' or 'Picked: all', and 'Not picked: ...'; older free text is read leniently."""
    m = re.search(r"^#+ User picks[^\n]*\n(.*?)(?=^## |\Z)", section, re.M | re.S)
    if not m:
        return None
    body = "\n".join(ln for ln in m[1].splitlines() if not re.search(r"skip|not picked|left out|none of", ln, re.I))
    if re.search(r"\ball (the )?findings\b|\bpicked:\s*all\b|\bfix(es)? everything\b", body, re.I):
        return {"*"}
    return set(re.findall(r"\b([HMLI]\d+)\b", body))


def resolver(fs, labels):
    """Finding id -> finding: its label (auditor.md: letter + count within the severity; for an older numbered report,
    letter + item number), else letter + count within the severity."""
    a = {f["label"]: f for f in fs}
    b = {f.get("alt", f["label"]): f for f in fs}
    return lambda x: a.get(x) or b.get(x)


def later_ids(doc) -> dict[str, str]:
    """Deferred-work id -> its text, from README's deferred-work list (each item starts with its id)."""
    out = {}
    for t, its in stages(doc):
        if t == later_heading(doc):
            for _, x in its:
                if (m := re.match(r"\s*([A-Za-z][\w]*[.\-]\d+)\b[:.]?\s*(.*)", x)):
                    out[m[1]] = m[2]
    return out


def split_fix(text: str) -> tuple[str, str]:
    """(change, test) from 'finding -> change -> test'; a leading '(gist)' segment is the finding again and dropped."""
    segs = [s.strip() for s in text.split("->") if s.strip()]
    if len(segs) > 1 and re.fullmatch(r"\(.*\)", segs[0]):
        segs.pop(0)
    test = segs.pop() if len(segs) > 1 and re.search(r"test|::", segs[-1], re.I) else ""
    return "; ".join(segs), test


def running(action, brief):
    """The start time (HH:MM) of a session on this brief that is working, or waiting on the user's answer to a question
    it just asked is NOT working: its Stop hook (build_pulse.py --idle) leaves an idle file, and the user's next prompt
    (--busy) or its next tool call removes it. An open terminal whose session finished its turn is therefore not running."""
    started = alive(action, brief)
    if started and (STATE / "idle" / f"{action}--{Path(brief).name}").exists():
        return None
    return started


def alive(action, brief):
    """The start time (HH:MM) of a session whose terminal is still open (the launch script's marker names a live process)."""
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


def live_text(d: dict) -> tuple[str, str, str]:
    """(what it is doing, ticks, when) for the strip, from pulse_data."""
    what = d["said"] or (d["what"].split(": ", 1)[-1][:70] if d["what"] else "waiting for its first step")
    ticks = f'{d["title"].split(":")[0]}: {d["done"]}/{d["total"]} ticked' if d["total"] else d["title"]
    ago_ = lambda s: "" if s is None else f"{s}s ago" if s < 60 else f"{s // 60} min ago"
    step = (f'same step {d["repeat"]} times in a row, last {ago_(d["since"])} (waiting on a run?)' if d["repeat"] >= 3
            else f'last step {ago_(d["since"])}' if d["since"] is not None else "")
    said = f'said {ago_(d["said_since"])}' if d["said"] and d["said_since"] is not None and d["said_since"] >= 120 else ""
    return what, ticks, " · ".join(x for x in (said, step, f'tests: {d["tests"]} ({ago_(d["tests_since"])})' if d["tests"] else "") if x)


def pulse_file(brief: str, action: str) -> Path:
    """Build and fix share the brief's pulse (one build session at a time); the other steps each have their own."""
    name = Path(brief).name
    return STATE / "pulse" / (f"{name}.json" if action in ("build", "fix") else f"{name}.{action}.json")


def headless(action: str, brief: str) -> bool:
    """The session runs as claude -p under its launch script (no terminal to close): it ends by itself. Reads the
    launch script's children from /proc/<pid>/task/<pid>/children instead of scanning every process."""
    try:
        pid = (STATE / "running" / f"{action}--{Path(brief).name}").read_text().split()[0]
        kids = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    except (OSError, IndexError):
        return False
    for k in kids:
        try:
            argv = Path(f"/proc/{k}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(Path(a.decode(errors="replace")).name == "claude" for a in argv[:2]) and b"-p" in argv:
            return True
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
    ticks = lambda sec: re.findall(r"^- \[([ xX~])\]", sec[1], re.M)
    act = active_part(note.read_text(encoding="utf-8"))[0] if action != "fix" and note.exists() else None
    sec = (next((x for x in secs if x[0].startswith(f"Part {act}:")), None) if act else None) or \
        next((x for x in secs if " " in ticks(x) or not ticks(x)), secs[-1] if secs else None)
    t = ticks(sec) if sec else []
    status = re.search(r"^Status:\s*(.+)$", sec[1], re.M) if sec else None
    now = time.time()
    note_at = note.stat().st_mtime if note.exists() else 0
    due = max(note_at, p.get("nudged", 0)) + NUDGE_MIN * 60       # the hook's rule: nudge when both the note and the last nudge are NUDGE_MIN old
    d = dict(next_in=max(0, int(due - now)), note_since=int(now - note_at) if note_at else None, title=sec[0] if sec else "", status=status[1].strip("* ") if status else "", done=sum(c != " " for c in t), total=len(t),
                what=p.get("what", ""), said=p.get("said", ""), since=int(now - p["at"]) if p.get("at") else None, tests=p.get("tests", ""),
                tests_since=int(now - p["tests_at"]) if p.get("tests_at") else None,
                said_since=int(now - p["said_at"]) if p.get("said_at") else None, repeat=p.get("repeat", 1))
    d["line"] = live_text(d)[2]
    return d


def last_session(w):
    """(action, session id, when) of the newest session started on this work whose terminal is closed, else None: what
    the Resume button reopens (claude --resume <id>), so nobody has to look up a session's name."""
    b = w.get("brief")
    if not b:
        return None
    found = []
    for a in ACTIONS:
        f = STATE / "sessions" / f"{a}--{Path(b).name}"
        if f.exists() and not alive(a, b) and (sid := f.read_text().strip()):
            found.append((f.stat().st_mtime, a, sid))
    if not found:
        return None
    t, a, sid = max(found)
    return a, sid, t


def stage_states(section, items):
    """Item states for a README section from the brief being built for it (its title starts with the section's name
    before ':'): closed, audited, built or ''."""
    key = section.split(":")[0].strip()
    for w in work():
        if key and w["brief"] and w["build"] and w["title"].startswith(key):
            rd = lambda r: (ROOT / r).read_text(encoding="utf-8") if r else None
            return item_states(rd(w["brief"]) or "", rd(w["build"]), rd(w["audit"]), items)
    return ["closed" if d else "" for d, _ in items]


# ---------------------------------------------------------------- the decisions board

def is_explainer(u: str) -> bool:
    """A link to a page that explains the card: a built HTML page, or a note in <root>/notes."""
    u = u.split("#")[0]
    return u.endswith(".html") or f"{wbrel()}/notes/" in u


def card_links(d) -> list[tuple[str, str]]:
    """Normalise a card's links to (label, url) pairs; accepts [label, url], {label/title, url/href}, or bare url strings."""
    out = []
    for item in d.get("links") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append((str(item[0]), str(item[1])))
        elif isinstance(item, dict) and (item.get("url") or item.get("href")):
            u = str(item.get("url") or item.get("href"))
            t = str(item.get("label") or item.get("title") or Path(u.split("#")[0]).stem or u)
            out.append((t, u))
        elif isinstance(item, str) and item.strip():
            u = item.strip()
            out.append((Path(u.split("#")[0]).stem or u, u))
    return out


def explains(doc) -> dict:
    """Page file name -> ids of the cards that link it."""
    out = {}
    for d in doc["decisions"]:
        for _, u in card_links(d):
            if is_explainer(u):
                out.setdefault(Path(u.split("#")[0]).name, []).append(d["id"])
    return {k: sorted(set(v), key=v.index) for k, v in out.items()}




ACTIONS = ("build", "fix", "audit", "spec", "revise", "revise-audit", "revise-questions")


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


def active_part(note: str) -> tuple[int | None, bool]:
    """(the part a build session works on, whether it is an earlier part being finished). Next part names the part to
    build, but a part before it left partly ticked (a statement added by your answers, say) is worked on first."""
    nxt = next_part(note)
    left = [k for k, its in sorted(note_items(note).items()) if nxt and k < nxt and any(i[0] for i in its) and not all(i[0] for i in its)]
    return (left[0], True) if left else (nxt, False)


def part_count(w) -> tuple[int, int]:
    """(parts built, parts in the brief) for a work."""
    if not (w and w.get("brief")):
        return 0, 0
    n = max((k for k, _ in parts((ROOT / w["brief"]).read_text(encoding="utf-8"))), default=0)
    if not w.get("build"):
        return 0, n
    note = (ROOT / w["build"]).read_text(encoding="utf-8")
    nxt = next_part(note)
    act, finishing = active_part(note)
    return (n if nxt is None else min(n, (act if finishing else nxt) - 1)), n


# ---- audits: what each found, what you picked, what was fixed (and with which test), what was deferred



def audit_secs(txt: str) -> dict[int, str]:
    return {int(m[1]): m[2] for m in re.finditer(r"^## Audit after part (\d+)[^\n]*\n(.*?)(?=^## Audit after part |\Z)", txt, re.M | re.S)}


def audit_meta(sec: str, prev: int, k: int) -> dict:
    """covers, date and verdict from the report's head (auditor.md): 'Covers parts 3 to 7 (2026-12-02).' and
    'Verdict: ...'; an older report without them: the parts since the last audit, and its last paragraph before the
    first finding."""
    head = re.split(r"^#{2,4} ", sec, maxsplit=1, flags=re.M)[0]
    cov = re.search(r"^Covers parts? ([^(\n]+?)\s*(?:\(|\.?$)", head, re.M | re.I)
    covers = cov[1].rstrip(".") if cov else (f"{prev + 1} to {k}" if k > prev + 1 else str(k))
    date = re.search(r"\d{4}-\d{2}-\d{2}", head) or re.search(r"^#+ User picks\D*(\d{4}-\d{2}-\d{2})", sec, re.M)
    v = re.search(r"^\**Verdict:?\**:?\s*(.+)$", head, re.M | re.I)
    if v:
        verdict = v[1]
    else:
        paras = [p.strip() for p in re.split(r"\n\s*\n", head) if p.strip() and not re.match(r"(\*\*)?(Severity count|Covers)", p.strip(), re.I)]
        verdict = paras[-1] if paras else ""
    return dict(covers=covers, date=(date[1] if date and date.re.groups else date[0]) if date else "", verdict=re.sub(r"\s+", " ", verdict))


def audit_data(w, allf=None, doc=None) -> dict:
    """{part k: audit} for a work's audit file, oldest first. An audit: its findings, each with its outcome (o: waiting,
    tofix, fixed, deferred, skipped), change, test and deferred id; the picks, the fix session's status, fix entries no
    finding matches (extra), and covers, date, verdict."""
    if not w.get("audit"):
        return {}
    if allf is None:
        allf = trails_cached(load()).get("_findings", [])
    later = later_ids(doc or load())
    atxt = (ROOT / w["audit"]).read_text(encoding="utf-8")
    note = (ROOT / w["build"]).read_text(encoding="utf-8") if w.get("build") else ""
    secs = audit_secs(atxt)
    out, prev = {}, 0
    for k in sorted(secs):
        fs = [f for f in allf if f["audit"] == w["audit"] and f["part"] == k]
        pk = picks(secs[k])
        status, ents = fixes(note, k)
        find = resolver(fs, [x["label"] for x in ents] + sorted(pk or ()))
        by, extra = {}, []
        for x in ents:
            f = find(x["label"])
            if f:
                by.setdefault(f["label"], x)
            else:
                extra.append(x)
        chosen = {f["label"] for x in (pk or ()) if (f := find(x))}
        for f in fs:
            x = by.get(f["label"])
            f.update(change="", test="", defer="", defer_text="", detail="")
            if x:
                ids = [i for i in later if re.search(rf"(?<![\w.]){re.escape(i)}(?![\w])", x["text"])]
                deferred = bool(re.search(r"deferr|deviation|accept", x["text"], re.I)) and (ids or re.match(r"\W*deferr", x["text"], re.I))
                f["o"] = ("deferred" if deferred else "fixed") if x["done"] else "tofix"
                f["change"], f["test"] = split_fix(x["text"])
                f["detail"] = "\n".join(x["detail"])
                if deferred and ids:
                    f["defer"], f["defer_text"] = ids[0], later[ids[0]]
                if deferred:                         # '-> deferred V2.3 -> why': the id is shown apart; keep the why
                    f["change"] = re.sub(r"^\W*deferr\w*\s*(?:to\s+)?(?:[A-Za-z]\w*[.\-]\d+)?\s*[;:,]?\s*", "", f["change"], flags=re.I)
            elif pk is None:
                f["o"] = "waiting"
            else:
                f["o"] = "tofix" if ("*" in pk or f["label"] in chosen) else "skipped"
        out[k] = dict(k=k, fs=fs, picks=pk, status=status, extra=extra, **audit_meta(secs[k], prev, k))
        prev = k
    return out


def audit_stats(d) -> dict:
    fs = d["fs"]
    c = collections.Counter(f["o"] for f in fs)
    n_pick = c["tofix"] + c["fixing"] + c["fixed"] + c["deferred"]
    n_done = c["fixed"] + c["deferred"]
    if d["picks"] is None and not n_pick:
        phase, cls = "Waits for your picks: read the findings and say which to fix.", "wait"
    elif n_done == n_pick:
        phase, cls = (f"All {n_pick} picked findings closed." if n_pick else "Nothing picked to fix."), "ok"
    elif n_done or d["status"]:
        phase, cls = f"Fixing: {n_done} of {n_pick} picked done.", "run"
    else:
        phase, cls = f"{n_pick} picked, no fix session has run yet.", "wait"
    counts = {s: sum(f["sev"] == s for f in fs) for s in SEV if any(f["sev"] == s for f in fs)}
    return dict(n=len(fs), n_pick=n_pick, n_done=n_done, phase=phase, cls=cls, counts=counts, status=d["status"], o=c)


# ---- Now


def note_items(note: str) -> dict:
    """{part: [[done, text, [[done, text], ...]], ...]} from the build note's '## Part k' sections; an indented checkbox
    is a sub-step, an indented plain line continues the last item. '[~]' (deferred, citing its deferred-work id) counts as done."""
    out = {}
    for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", note, re.M | re.S):
        its = []
        for ln in m[2].splitlines():
            if (c := re.match(r"(\s*)- \[([ xX~])\] (.*)", ln)):
                if c[1] and its:
                    its[-1][2].append([c[2] != " ", c[3]])
                else:
                    its.append([c[2] != " ", c[3], []])
            elif its and ln.startswith("  ") and ln.strip():
                (its[-1][2][-1] if its[-1][2] else its[-1])[1] += " " + ln.strip()
        out[int(m[1])] = its
    return out


# ---- questions a session left for you in the build note's ## Next (the Open line), and your answers

ANSWERS = STATE / "answers"   # one file per build note: your answers and questions on its Open items, and the replies


def open_questions(w) -> list[dict]:
    """The questions for the user in the build note's ## Next: numbered items indented under the Open line (first line
    the question in 2 or 3 sentences, further indented lines the details), else '(1) ... (2) ...' on the line itself."""
    if not (w and w.get("build")):
        return []
    try:
        txt = (ROOT / w["build"]).read_text(encoding="utf-8")
    except OSError:
        return []
    m = re.search(r"^## Next[ \t]*\n(.*)\Z", txt, re.M | re.S)
    lines = m[1].split("\n") if m else []
    i = next((i for i, l in enumerate(lines) if re.match(r"\s*-\s*Open\b[^:]*:", l)), None)
    if i is None:
        return []
    head = lines[i].split(":", 1)[1].strip()
    qs: list[dict] = []
    for l in lines[i + 1:]:
        if l.strip() and not l[:1].isspace():
            break
        if (n := re.match(r"\s+(?:\d+[.)]|\(\d+\))\s+(.*)", l)):
            qs.append({"q": n[1].strip(), "more": []})
        elif qs:
            qs[-1]["more"].append(l.strip())
    if qs:
        return qs
    if not head or re.match(r"(nothing|none|no open)\b", head, re.I):
        return []
    parts = [q.strip(" ;.") for q in re.split(r"\(\d+\)\s*", head) if q.strip(" ;.")]
    return [{"q": q, "more": []} for q in (parts if re.search(r"\(\d+\)", head) else [head])]


def answers_file(w) -> Path:
    return ANSWERS / Path(w["build"]).name


ENTRY = re.compile(r"^## (Answer|Ask|Reply) (\d{4}-\d\d-\d\d \d\d:\d\d)\n\nQuestion: (.*?)\n\n(.*?)(?=^## (?:Answer|Ask|Reply) \d|\Z)", re.M | re.S)


def thread(w) -> dict[str, list[tuple[str, str, str]]]:
    """{question: [(kind, time, text), ...]} in file order. Kinds: Answer (yours; the latest counts), Ask (your question
    about the item), Reply (a session's answer to an Ask). A question the session has since dropped is ignored."""
    try:
        txt = answers_file(w).read_text(encoding="utf-8")
    except OSError:
        return {}
    out: dict[str, list] = {}
    for m in ENTRY.finditer(txt):
        out.setdefault(m[3].strip(), []).append((m[1], m[2], m[4].strip()))
    return out


def answer_of(entries) -> str | None:
    return next((t for k, _, t in reversed(entries) if k == "Answer"), None)


def asks_open(entries) -> bool:
    """Your last Ask on the item has no Reply after it."""
    last = next((k for k, _, _ in reversed(entries) if k in ("Ask", "Reply")), None)
    return last == "Ask"


def answer(build: str, question: str, text: str, kind: str = "answer") -> None:
    ws = {w["build"]: w for w in work() if w.get("build")}
    w, text = ws.get(build), text.strip()
    if not w or question not in [q["q"] for q in open_questions(w)]:
        raise ValueError("that question is no longer open in the build note")
    if not text or len(text) > 20000:
        raise ValueError("empty text" if not text else "text too long")
    if "\n## " in "\n" + text:
        text = re.sub(r"^## ", "### ", text, flags=re.M)              # a heading of yours never starts a new entry
    f = answers_file(w)
    ANSWERS.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        f.write_text(f"# Answers and questions on the open items in {w['build']}\n\n"
                     "The latest Answer per item counts; an Ask waits for a Reply (/workbench:revise questions).\n", encoding="utf-8")
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(f"\n## {'Ask' if kind == 'ask' else 'Answer'} {datetime.now():%Y-%m-%d %H:%M}\n\nQuestion: {question}\n\n{text}\n")


# ---- Build


# ---- Cards


# ---- Map: the project's own picture of how its code fits together (docs/map.html), listed under Documents.
# A project document, not a workbench one: it lives outside the workbench root.

def map_path() -> Path:
    """Where the project's map page is (or would be): board.map in the decisions file, else docs/map.html."""
    return (ROOT / ((board_key(YAML, "map") if YAML.exists() else None) or "docs/map.html")).resolve()


def map_file() -> Path | None:
    """The project's map page, when it exists inside the project."""
    p = map_path()
    return p if p.is_file() and p.suffix == ".html" and p.is_relative_to(ROOT) else None


def changed_since(t: float) -> list[str]:
    """Code files (tracked or new) changed after time t: what a map written then may not show. Docs, reports and data are
    not code."""
    try:
        fs = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.split()
    except Exception:
        return []
    skip = ("docs/", "reports/", "data/", ".workbench/", wbrel() + "/", rel(reports_dir()) + "/")
    return [f for f in fs if not f.startswith(skip) and (p := ROOT / f).is_file() and p.stat().st_mtime > t]


# ---- Documents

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


# ---- /doc/ pages: the spine strip


# ---------------------------------------------------------------- pages and scripts


# ---------------------------------------------------------------- actions

# The model each step runs on is its skill's `model:` frontmatter (skills/<step>/SKILL.md), so it is set in one place.
# Judgment the user relies on (research, design, the auditor agent) runs on Opus; work against a decided card or an
# approved brief runs on Sonnet; each check runs on the other model than the work it checks.
def model(action: str) -> str | None:
    p = HERE.parent / "skills" / ("build" if action == "fix" else action.split("-")[0]) / "SKILL.md"
    m = re.search(r"^model: *(\S+)", p.read_text(encoding="utf-8"), re.M) if p.exists() else None
    return m[1] if m else None


PROMPTS = {"frame": "/workbench:frame {a}", "scope": "/workbench:scope {a}", "research": "/workbench:research {a}", "record": "/workbench:record",
           "design": "/workbench:design {a}", "brief": "/workbench:brief {a}", "revise": "/workbench:revise {a}", "revise-audit": "/workbench:revise audit {a}", "revise-questions": "/workbench:revise questions {a}", "build": "/workbench:build {a}", "fix": "/workbench:build {a} fix",
           "audit": "/workbench:audit {a}", "spec": "/workbench:spec {a}", "free": "{a}"}


def tidy_state() -> list[str]:
    """Drop what no session reads any more: launch scripts and hand-made prompt files a week old, pulse files of
    work with no build note, and relaunch flags with no session running. Returns what it removed."""
    gone, week = [], time.time() - 7 * 86400
    pats = ("launch-*", "*-prompt-*", "*.disabled")
    for f in {f for p in pats for f in STATE.glob(p) if f.is_file()}:
        if f.stat().st_mtime < week:
            f.unlink(missing_ok=True)
            gone.append(f.name)
    for f in (STATE / "pulse").glob("*.json"):
        if not (STEPS["builds"] / (f.name.split(".md")[0] + ".md")).exists() and f.stat().st_mtime < week:
            f.unlink(missing_ok=True)
            gone.append(f"pulse/{f.name}")
    for f in (STATE / "relaunch").glob("*"):
        if not running("build", f"{rel(STEPS['briefs'])}/{f.name}"):
            f.unlink(missing_ok=True)
            gone.append(f"relaunch/{f.name}")
    return gone

def agent_name() -> str:
    """The active agent CLI backend: --agent, else WORKBENCH_AGENT, else 'agy' if on PATH, else 'claude'."""
    cand = (AGENT or os.environ.get("WORKBENCH_AGENT") or "").strip().lower()
    if cand in ("agy", "claude"):
        return cand
    return "agy" if shutil.which("agy") else "claude"


def auto_chain_enabled() -> bool:
    """Auto-chaining (process kill + relaunch loop) is opt-in via WORKBENCH_AUTO_CHAIN=1 (off by default)."""
    return (ENV.get("WORKBENCH_AUTO_CHAIN") or os.environ.get("WORKBENCH_AUTO_CHAIN")) == "1"


# Default Antigravity (`agy`) models by step tier — strictly capped at low/medium reasoning, no carbon or high models.
# Override any tier with WORKBENCH_AGY_MODEL_LOW / WORKBENCH_AGY_MODEL_MED / WORKBENCH_AGY_MODEL_JUDGMENT.
AGY_LOW_ACTIONS = {"setup", "record", "scope", "revise", "revise-audit", "revise-questions", "spec"}
AGY_JUDGMENT_ACTIONS = {"frame", "research", "design"}
AGY_DEFAULTS = {
    "low": "gemini-4-hydrogen-low",
    "med": "gemini-4-hydrogen-medium",
    "judgment": "gemini-4-neon-low",
}


def agy_model(action: str, part_model: str | None = None) -> str:
    """Resolve the Antigravity model id for an action (low/medium reasoning only; no carbon or high)."""
    env = {**os.environ, **ENV}
    low = env.get("WORKBENCH_AGY_MODEL_LOW") or AGY_DEFAULTS["low"]
    med = env.get("WORKBENCH_AGY_MODEL_MED") or AGY_DEFAULTS["med"]
    judg = env.get("WORKBENCH_AGY_MODEL_JUDGMENT") or AGY_DEFAULTS["judgment"]
    if part_model == "opus":
        return judg
    if part_model == "sonnet":
        return med
    if part_model and part_model.startswith(("gemini-", "claude-")):
        return part_model
    if action in AGY_LOW_ACTIONS:
        return low
    if action in AGY_JUDGMENT_ACTIONS:
        return judg
    return med


def agent_command(prompt: str, *, resume: str | None = None, model_name: str | None = None, backend: str | None = None) -> str:
    """Base CLI command to launch or resume an agent session."""
    be = backend or agent_name()
    if be == "agy":
        if resume:
            return f"agy --resume {shlex.quote(resume)}"
        model_ = f"--model {shlex.quote(model_name)} " if model_name else ""
        return f"agy {model_}-i {shlex.quote(prompt)}" if prompt else f"agy {model_}".strip()
    if resume:
        return f"claude --resume {shlex.quote(resume)}"
    model_ = f"--model {model_name} " if model_name else ""
    return f"claude {model_}{shlex.quote(prompt)}" if prompt else "claude"


def launch(action: str, arg: str) -> str:
    """Open a terminal running the active agent CLI with this step's prompt. Without a known terminal, return the command to paste."""
    resume = None
    if action == "resume":                          # arg is "<action>:<brief>": reopen the newest session of that action on that brief
        action, _, arg = arg.partition(":")
        sf = STATE / "sessions" / f"{action}--{Path(arg).name}"
        if action not in ACTIONS or not is_brief(arg) or not sf.exists():
            raise ValueError("no session to resume")
        if alive(action, arg):
            raise ValueError("that session is still open in a terminal")
        resume = sf.read_text().strip()
    if action not in PROMPTS or not SAFE_ARG.fullmatch(arg):
        raise ValueError("unknown action, or characters not allowed in the text")
    if action in ACTIONS and not is_brief(arg):
        raise ValueError(f"not a brief in {rel(STEPS['briefs'])}")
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
    backend = agent_name()
    m = agy_model(action, part_model) if backend == "agy" else (part_model if part_model in ("opus", "sonnet") else model(action))
    cmd = agent_command(prompt, resume=resume, model_name=m, backend=backend)
    STATE.mkdir(exist_ok=True)
    tidy_state()
    script = STATE / f"launch-{action}-{datetime.now():%Y%m%d-%H%M%S}.sh"   # one per launch: two quick clicks never share one
    # A session on a brief leaves a marker while the agent runs, so the dashboard shows it instead of a Start button.
    name = Path(arg).name
    mark = shlex.quote(str(STATE / "running" / f"{action}--{name}")) if action in ACTIONS else ""
    pre = f'mkdir -p "$(dirname {mark})"; echo "$$ $(date +%H:%M)" > {mark}\n' if mark else ""
    if mark and backend == "claude":
        # Three things per session on a brief: the session id (kept after the terminal closes, so the Now list can offer
        # "Reopen the session": claude --resume <id>), an idle file (written by the Stop hook when the session has finished
        # its turn, removed by the next prompt or tool call: the board shows "working" only without it), and the hooks.
        idle = shlex.quote(str(STATE / "idle" / f"{action}--{name}"))
        sess = shlex.quote(str(STATE / "sessions" / f"{action}--{name}"))
        pre += f'export WORKBENCH_IDLE={idle}\nrm -f {idle}\n'
        pulse_py = f"python3 {shlex.quote(str(HERE / 'build_pulse.py'))}"
        hooks = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": pulse_py + " --busy", "timeout": 10}]}],
                 "Stop": [{"hooks": [{"type": "command", "command": pulse_py + " --idle", "timeout": 10}]}]}
        if action in ("build", "fix"):              # the hook that records each step and asks for the note when it goes stale
            hooks["PostToolUse"] = [{"matcher": "*", "hooks": [{"type": "command", "command": pulse_py, "timeout": 10}]}]
            hooks["Stop"][0]["hooks"].append({"type": "command", "command": pulse_py + " --stop", "timeout": 10})
            pre += (f"export WORKBENCH_NOTE={shlex.quote(str(STEPS['builds'] / name))}\n"
                    f"export WORKBENCH_PULSE={shlex.quote(str(STATE / 'pulse' / (name + '.json')))}\n")
        script.with_suffix(".json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
        pre += ('startsid() { sid=$(python3 -c "import uuid; print(uuid.uuid4())"); '
                f'mkdir -p "$(dirname {sess})"; echo "$sid" > {sess}; }}\n')
        if not resume:
            cmd = cmd.replace("claude ", 'claude --session-id "$sid" ', 1)
        cmd = cmd.replace("claude ", f"claude --settings {shlex.quote(str(script.with_suffix('.json')))} ", 1)
        cmd = ("" if resume else "startsid\n") + cmd
        if action == "build" and not resume and auto_chain_enabled():
            # Opt-in auto-chaining (WORKBENCH_AUTO_CHAIN=1): build_pulse.py's Stop hook flags a relaunch
            flag = shlex.quote(str(STATE / "relaunch" / name))
            pre += f"export WORKBENCH_RELAUNCH={flag}\n"
            # the flag holds the next session's prompt (the same part after a handoff, the next part after a finished one)
            run = cmd.replace(shlex.quote(prompt), '"$prompt"').replace("startsid\n", "")
            cmd = (f"prompt={shlex.quote(prompt)}\nfor n in $(seq 1 12); do\n  rm -f {flag}\n  startsid\n"
                   f"  {run}\n  [ -s {flag} ] || break\n  prompt=$(cat {flag})\n"
                   f"  echo; echo \"Handoff ($n): a fresh session starts: $prompt\"; sleep 3\ndone\nrm -f {flag}")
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
        return f"No terminal found. Run: bash {script}"
    return f"Opened a terminal: {prompt or backend}"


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
        raise ValueError(f"not a brief in {rel(STEPS['briefs'])}")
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
        raise ValueError(f"not a brief in {rel(STEPS['briefs'])}")
    p = ROOT / path
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    if any(re.match(r"Approved:", ln) for ln in lines):
        return
    i = next((k + 1 for k, ln in enumerate(lines) if ln.startswith("# ")), 0)
    lines.insert(i, f"\nApproved: {datetime.now():%Y-%m-%d}\n")
    p.write_text("".join(lines), encoding="utf-8")

# ---------------------------------------------------------------- check

def init(root: str | None = None) -> list[str]:
    """Create what the loop needs and is missing; never overwrite. Returns what was created. A new project gets its
    workbench folder at root (default "workbench"); an existing one keeps the root it has."""
    global WB, YAML, STEPS
    made = []
    if not YAML.exists():
        name = (root or DEFAULT_ROOT).strip("/")
        if not re.fullmatch(r"[\w.-]+", name) or name.startswith("."):
            raise ValueError(f"root must be one top-level folder name, not {name!r}")
        WB, YAML = ROOT / name, ROOT / name / "decisions.yaml"
        STEPS = {k: WB / k for k in STEPS}
        WB.mkdir(exist_ok=True)
        tpl = (HERE / "templates" / "decisions.yaml").read_text(encoding="utf-8")
        YAML.write_text(re.sub(r"^(  root: )\S+", lambda m: m[1] + name, tpl, count=1, flags=re.M), encoding="utf-8")
        made.append(rel(YAML))
    elif root and root.strip("/") != wbrel():
        raise ValueError(f"this project's workbench root is {wbrel()}/ already ({rel(YAML)})")
    for d in [*STEPS.values(), WB / "notes"]:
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


def _git(*a, check=True) -> str:
    r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode:
        raise ValueError(f"git {' '.join(a)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".html", ".txt", ".json", ".svg", ".csv", ".tex"}


def set_board_root(text: str, name: str) -> str:
    """The decisions file with board.root set, as a line edit that keeps comments and layout."""
    m = BOARD_KEY.search(text)
    if not m:
        if re.search(r"^board:", text, re.M):
            raise ValueError("board: is not a block mapping in the decisions file; set board.root by hand")
        return f"board:\n  root: {name}\n" + text
    block = m[1]
    if re.search(r"^[ \t]+root:", block, re.M):
        block = re.sub(r"^([ \t]+root:[ \t]*)[^#\n]*?([ \t]*(?:#.*)?)$", lambda k: f"{k[1]}{name}{k[2]}", block, count=1, flags=re.M)
    else:
        ind = re.match(r"[ \t]*", next((ln for ln in block.splitlines() if ln.strip()), "  "))[0] or "  "
        block = f"{ind}root: {name}\n" + block
    return text[:m.start(1)] + block + text[m.end(1):]


def migrate(to: str = DEFAULT_ROOT, dry: bool = False) -> list[str]:
    """Move an old project's workbench files from docs/ to their own root folder (git mv), set board.root, and rewrite
    the exact old paths (docs/briefs/..., /doc/docs/notes/...) in the moved files, README.md, SPEC.md, CLAUDE.md and the
    board's comment threads. Refuses to run on uncommitted changes in what it touches. Returns what it did (or would do)."""
    to = to.strip("/")
    if not re.fullmatch(r"[\w.-]+", to) or to.startswith(".") or to == LEGACY_ROOT:
        raise ValueError(f"--to must be one new top-level folder name, not {to!r}")
    if YAML != ROOT / LEGACY_ROOT / "decisions.yaml" or not YAML.exists():
        raise ValueError(f"nothing to migrate: the decisions file is {rel(YAML) if YAML.exists() else 'missing'}, "
                         f"and only a project with {LEGACY_ROOT}/decisions.yaml has the old layout")
    old, target = ROOT / LEGACY_ROOT, ROOT / to
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"{to}/ already exists and is not empty")
    if _git("rev-parse", "--is-inside-work-tree", check=False).strip() != "true":
        raise ValueError("not a git repository: migrate moves files with git mv")
    items = [n for n in WB_ITEMS if (old / n).exists()]
    others = [rel(ROOT / f) for f in ("README.md", "SPEC.md", "AGENTS.md", "CLAUDE.md") if (ROOT / f).is_file()]
    if (dirty := _git("status", "--porcelain", "--", *(f"{LEGACY_ROOT}/{n}" for n in items), *others).rstrip()):
        raise ValueError("uncommitted changes in files migrate moves or rewrites; commit or stash them first:\n" + dirty)
    untracked = _git("ls-files", "--others", "--", *(f"{LEGACY_ROOT}/{n}" for n in items)).split()
    if untracked:                              # ignored files git mv would leave behind or refuse
        raise ValueError("files under the folders to move that git does not track (ignored?); move or delete them first:\n" + "\n".join(untracked[:20]))
    pat = re.compile(rf"(?<![\w.-]){re.escape(LEGACY_ROOT)}/({'|'.join(map(re.escape, items))})(?![\w-]|\.\w)")
    new_text = set_board_root(YAML.read_text(encoding="utf-8"), to)   # fails early on a board it cannot edit
    # what to rewrite, by its path now: every text file being moved, the project's top files, the board's comment threads
    moved = [p for n in items for p in ([old / n] if (old / n).is_file() else sorted((old / n).rglob("*"))) if p.is_file()]
    scan = [p for p in moved if p.suffix in TEXT_SUFFIXES] + [ROOT / f for f in others] + sorted((COMMENTS).glob("*.md"))
    out = [("would " if dry else "") + f"create {to}/"]
    out += [("would " if dry else "") + f"git mv {LEGACY_ROOT}/{n} {to}/{n}" for n in items]
    out.append(("would " if dry else "") + f"set board.root: {to} in {to}/decisions.yaml")
    rewrites = []
    for p in scan:
        try:
            t = new_text if p == YAML else p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        n = len(pat.findall(t))
        if n:
            dest = target / p.relative_to(old) if p.is_relative_to(old) else p
            rewrites.append((dest, pat.sub(lambda m: f"{to}/{m[1]}", t)))
            out.append(("would rewrite " if dry else "rewrote ") + f"{n} path{'s' if n != 1 else ''} in {rel(dest)}")
    left = sorted(p.name + ("/" if p.is_dir() else "") for p in old.iterdir() if p.name not in items) if old.is_dir() else []
    if left:
        out.append(f"left in {LEGACY_ROOT}/ as project documents: {', '.join(left)}")
    if dry:
        return out
    target.mkdir(exist_ok=True)
    for n in items:
        _git("mv", f"{LEGACY_ROOT}/{n}", f"{to}/{n}")
    (target / "decisions.yaml").write_text(new_text, encoding="utf-8")
    for dest, t in rewrites:
        dest.write_text(t, encoding="utf-8")
    locate()
    out.append(f"done: the workbench root is {wbrel()}/. Review with git status, run workbench check, then commit.")
    return out


def check() -> list[str]:
    """Decision docs agree: ids unique, references exist (bare card ids, 'decided A1, A2', 'decided A1–A6'), decided cards
    complete, superseded text gone, SPEC cites touches."""
    if not YAML.exists():
        return [f"no {DEFAULT_ROOT}/decisions.yaml (or {LEGACY_ROOT}/decisions.yaml in an older project): run workbench init"]
    try:
        doc, bad = load(), []
    except (yaml.YAMLError, OSError) as ex:
        return [f"{rel(YAML)}: cannot be read as YAML: {ex}"]
    if YAML.parent.resolve() != WB.resolve():
        bad.append(f"{rel(YAML)}: board.root says {wbrel()}, but the decisions file is in {rel(YAML.parent)}/ "
                   f"(move the files there, or correct board.root)")
    cards = [c for c in doc["decisions"] if isinstance(c, dict) and c.get("id")]
    if len(cards) != len(doc["decisions"]):
        bad.append("a decisions entry is not a mapping with an id")
    by_id = {c["id"]: c for c in cards}
    if len(by_id) != len(cards):
        bad.append("duplicate card ids")
    for c in cards:
        opts = c.get("options") or []
        if not all(isinstance(o, dict) and "key" in o for o in opts):
            bad.append(f"{c['id']}: every option needs a key")
            opts = [o for o in opts if isinstance(o, dict) and "key" in o]
        cid_, st = c.get("id", "?"), c.get("status", "open")
        if st not in ("draft", "open", "decided"):
            bad.append(f"{cid_}: unknown status {st}")
        if not (c.get("title") and c.get("question")):
            bad.append(f"{cid_}: needs a title and a question")
        if st != "draft" and not (opts and c.get("rec") in {o["key"] for o in opts}):
            bad.append(f"{cid_}: needs options and a rec among them")
        if st == "decided" and not c.get("choice"):
            bad.append(f"{cid_}: decided without a choice")
        bad += [f"{cid_}: depends on unknown {d}" for d in ([c["depends"]] if isinstance(c.get("depends"), str) else c.get("depends") or []) if d not in by_id]
    texts = {rel(p): p.read_text(encoding="utf-8") for p in [ROOT / "README.md", ROOT / "SPEC.md", *WB.glob("*.md")] if p.exists()}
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
    later = later_ids(doc)
    for p in [*STEPS["briefs"].glob("*.md"), *STEPS["builds"].glob("*.md"), *STEPS["audits"].glob("*.md")]:
        bad += [f"{rel(p)}: deferred {i}, which is not on the deferred-work list in README.md"
                for i in sorted(set(re.findall(r"\bdeferred ([A-Za-z]\w*[.\-]\d+)\b", p.read_text(encoding="utf-8")))) if i not in later]
    bad += run_checks(doc)
    letters = "".join(g["prefix"] for g in doc["groups"] if len(str(g.get("prefix", ""))) == 1)
    token = re.compile(rf"(?<![§\w.\-/#])[{letters}]\d{{1,2}}\b(?![.\-]\d)") if letters else None
    for n, t in texts.items():
        bad += [f"{n}: 'decided {i}' but {i} is not a decided card" for i in sorted(decided_refs(t))
                if by_id.get(i, {}).get("status") != "decided"]
        if token:   # a bare letter-and-number is a card (a SPEC section is written §3), and must exist
            bad += [f"{n}:{k}: no card {m[0]} (write a SPEC section as §3)" for k, l in enumerate(t.splitlines(), 1)
                    for m in token.finditer(l) if m[0] not in by_id]
    return bad


def run_checks(doc) -> list[str]:
    """The project's own rules: each command in board.checks runs from the project root; a non-zero exit is a failure."""
    cmds = doc["board"].get("checks") or []
    if isinstance(cmds, str):
        cmds = [cmds]
    bad = []
    for cmd in cmds:
        try:
            r = subprocess.run(str(cmd), shell=True, cwd=ROOT, capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            bad.append(f"check '{cmd}' timed out")
            continue
        if r.returncode:
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-12:])
            bad.append(f"check '{cmd}' failed (exit {r.returncode})" + (f":\n{tail}" if tail else ""))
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

def html_doc(p: Path) -> bool:
    """An HTML page /doc/ serves as it is: one under the workbench root (explainers), in the project's docs/ folder, or
    the project's map page."""
    p = p.resolve()
    return p.is_relative_to(WB.resolve()) or p.is_relative_to((ROOT / "docs").resolve()) or p == map_path()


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
        locate()
        path = self.path.split("?")[0].split("#")[0]
        try:
            qs = urllib.parse.parse_qs(self.path.partition("?")[2])
            if path == "/api/state":
                return self.reply(json.dumps(api.state(sys.modules[__name__])).encode(), "application/json", head=head)
            if path == "/api/link":
                p, frag = api.link_target(sys.modules[__name__], qs.get("u", [""])[0])
                return self.reply(json.dumps(dict(path=p, frag=frag)).encode(), "application/json", head=head)
            if path == "/api/key":
                return self.reply(api.key(sys.modules[__name__]).encode(), "text/plain", head=head)
            if path == "/api/doc":
                try:
                    return self.reply(json.dumps(api.document(sys.modules[__name__], qs.get("path", [""])[0])).encode(), "application/json", head=head)
                except FileNotFoundError:
                    return self.send_error(404)
            if path in ("/", "/index.html"):
                return self.reply((HERE / "web" / "index.html").read_bytes(), head=head)
            if path in ("/app.js", "/read.js", "/style.css"):
                kinds = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
                f = HERE / "web" / path[1:]
                return self.reply(f.read_bytes(), kinds[f.suffix], head=head)
            old = {"/cards": "#/cards", "/build": "#/work", "/library": "#/docs", "/audits": "#/work"}   # the pages of earlier versions
            if path in old or path == "/map":
                to = "#/doc/" + rel(map_path()) if path == "/map" else old[path]
                if qs.get("w") and path in ("/build", "/audits"):
                    to = "#/work/" + urllib.parse.quote(qs["w"][0]) + ("/audit" if path == "/audits" else "")
                self.send_response(302)
                self.send_header("Location", "/" + to)
                self.end_headers()
                return
            if path.startswith("/doc/") and (p := self.inside(path[5:], {".html"})) and html_doc(p):
                return self.reply(p.read_bytes(), mtime=p.stat().st_mtime, head=head)
            if path.startswith("/doc/") and (p := self.inside(path[5:], {".md"})):      # links in older comment files
                self.send_response(302)
                self.send_header("Location", "/#/doc/" + urllib.parse.quote(rel(p)))
                self.end_headers()
                return
            types = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
            if path.startswith("/raw/") and (p := self.inside(path[5:], types)):
                return self.reply(p.read_bytes(), types[p.suffix], mtime=p.stat().st_mtime, head=head)
            rd = reports_dir().resolve()
            p = (rd / path.lstrip("/")).resolve()
            if p.suffix == ".html" and p.is_file() and p.is_relative_to(rd):
                return self.reply(p.read_bytes(), mtime=p.stat().st_mtime, head=head)
        except Exception as ex:                                # show the error instead of a dead page
            return self.reply(f"{type(ex).__name__}: {ex}".encode(), "text/plain; charset=utf-8", code=500, head=head)
        self.send_error(404)

    do_GET = lambda self: self.route()
    do_HEAD = lambda self: self.route(head=True)

    def do_POST(self):
        if not self.allowed():
            return
        locate()
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if not 0 <= n <= 1_000_000:
            return self.reply(b"bad length", "text/plain", code=400)
        raw = self.rfile.read(n).decode("utf-8")
        try:
            if self.path == "/inbox":
                STATE.mkdir(exist_ok=True)
                stamp = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
                block = f"Sent from the board {stamp}\n\n{raw}\n"
                prior = INBOX.read_text(encoding="utf-8") if INBOX.exists() else ""      # marks not yet recorded stay: a second Send adds to them
                INBOX.write_text(prior + ("\n---\n\n" if prior else "") + block, encoding="utf-8")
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
            elif self.path == "/answer":
                b = json.loads(raw)
                answer(str(b.get("build", "")), str(b.get("question", "")), str(b.get("text", "")), str(b.get("kind", "answer")))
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


def cards_cli(ids: list[str], listing: bool) -> str:
    """Cards without reading the decisions file whole: one line each (--list), or the named cards' yaml as written,
    each headed by its line range, so a session can read or edit just those lines."""
    if not YAML.exists():
        return f"no {DEFAULT_ROOT}/decisions.yaml: run workbench init"
    lines = YAML.read_text(encoding="utf-8").split("\n")
    starts = [(i, m[1], m[2]) for i, l in enumerate(lines) if (m := re.match(r"^(\s*)- id:\s*['\"]?([\w.-]+)", l))]
    if listing or not ids:
        doc = load()
        return "\n".join(f'{c.get("id")} [{c.get("status", "open")}] {c.get("title", "")}' + (f' -> {c["choice"]}' if c.get("choice") else "")
                         for c in doc["decisions"])
    out = []
    for want in ids:
        hit = next(((i, ind) for i, ind, cid in starts if cid == want), None)
        if not hit:
            out.append(f"# {want}: no such card")
            continue
        i, ind = hit
        j = i + 1
        while j < len(lines) and not (lines[j].strip() and (len(lines[j]) - len(lines[j].lstrip()) < len(ind)
                                                            or re.match(rf"^{ind}- ", lines[j]))):
            j += 1
        while j > i + 1 and not lines[j - 1].strip():
            j -= 1
        out.append(f"# {want}: {rel(YAML)} lines {i + 1}-{j}\n" + "\n".join(lines[i:j]))
    return "\n\n".join(out)


def answers_cli(note: str) -> str:
    """The Open items of a build note's ## Next with the user's latest answer to each (and an unreplied Ask), so a
    session reads only what is live instead of the whole answers file."""
    if not (ROOT / note).is_file():
        sys.exit(f"no such note: {note}")
    w = {"build": rel(ROOT / note) if (ROOT / note).exists() else note}
    qs, th = open_questions(w), thread(w)
    if not qs:
        return "no open items in ## Next"
    out = []
    for k, q in enumerate(qs, 1):
        es = th.get(q["q"], [])
        a = answer_of(es)
        out.append(f"{k}. {q['q']}\n   Answer: " + (a.replace("\n", "\n   ") if a else "(none yet: leave the item open)")
                   + ("\n   (the user also asked a question that has no reply yet)" if asks_open(es) else ""))
    return "\n\n".join(out)


def note_cli(note: str, args: list[str]) -> str:
    """One section of a build note: 'next' (## Next) or 'part <k>' (## Part <k>), headed with its line range."""
    p = ROOT / note
    if not p.is_file():
        sys.exit(f"no such note: {note}")
    if args == ["next"]:
        pat, label = re.compile(r"^## Next\b"), "## Next"
    elif len(args) == 2 and args[0] == "part" and re.fullmatch(r"\d+", args[1]):
        pat, label = re.compile(rf"^## Part {args[1]}\b"), f"## Part {args[1]}"
    else:
        sys.exit(f"usage: workbench note {rel(STEPS['builds'])}/<file>.md next|part <k>")
    lines = p.read_text(encoding="utf-8").split("\n")
    i = next((idx for idx, ln in enumerate(lines) if pat.match(ln)), None)
    if i is None:
        sys.exit(f"no {label} section in {note}")
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1
    while j > i + 1 and not lines[j - 1].strip():
        j -= 1
    disp = rel(p) if p.resolve().is_relative_to(ROOT) else str(p)
    return f"# {disp} lines {i + 1}-{j}\n" + "\n".join(lines[i:j])


def main():
    global PORT, ENV, AGENT
    ap = argparse.ArgumentParser(description="workbench dashboard; run from the project root")
    ap.add_argument("command", nargs="?", choices=["serve", "check", "init", "card", "answers", "note", "tidy", "root", "migrate"], default="serve")
    ap.add_argument("args", nargs="*", help="card: card ids (none: all, one line each); answers: build note; note: <note> next|part <k>")
    ap.add_argument("--list", action="store_true", help="card: one line per card")
    ap.add_argument("--root", help=f"init: the workbench folder of a new project (default {DEFAULT_ROOT})")
    ap.add_argument("--to", default=DEFAULT_ROOT, help=f"migrate: the new workbench folder (default {DEFAULT_ROOT})")
    ap.add_argument("--dry-run", action="store_true", help="migrate: print what it would do, change nothing")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--agent", choices=["agy", "claude"], default=None, help="agent CLI to launch (default: WORKBENCH_AGENT, else agy if on PATH, else claude)")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="set in every session a button opens")
    a = ap.parse_args()
    if a.command == "init":
        try:
            made = init(a.root)
        except ValueError as ex:
            sys.exit(str(ex))
        print("created: " + ", ".join(made) if made else "nothing to create")
        return
    if a.command == "root":                 # for skills and scripts: where the workbench's files live
        print(wbrel())
        return
    if a.command == "migrate":
        try:
            print("\n".join(migrate(a.to, a.dry_run)))
        except ValueError as ex:
            sys.exit(str(ex))
        return
    if a.command == "tidy":
        print("removed: " + ", ".join(g) if (g := tidy_state()) else "nothing to remove")
        return
    if a.command == "card":
        print(cards_cli(a.args, a.list))
        return
    if a.command == "answers":
        if len(a.args) != 1:
            sys.exit(f"usage: workbench answers {rel(STEPS['builds'])}/<file>.md")
        print(answers_cli(a.args[0]))
        return
    if a.command == "note":
        if len(a.args) < 2:
            sys.exit(f"usage: workbench note {rel(STEPS['builds'])}/<file>.md next|part <k>")
        print(note_cli(a.args[0], a.args[1:]))
        return
    if a.command == "check":
        bad = check()
        print("\n".join(bad) if bad else "decision docs agree")
        sys.exit(1 if bad else 0)
    PORT, ENV, AGENT = a.port, dict(kv.split("=", 1) for kv in a.env), a.agent
    print(f"workbench for {ROOT.name} at http://localhost:{PORT}/   (Ctrl-C to stop)", flush=True)
    try:
        http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except OSError as ex:
        sys.exit(f"port {PORT}: {ex.strerror}. Is a board already running? Try --port.")


if __name__ == "__main__":
    main()
