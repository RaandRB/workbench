"""JSON for the dashboard front end (board/web/): what the repo says, shaped for the page.

board.py owns the reading of the repo (cards, briefs, build notes, audits); this module only arranges that into the
objects the page shows, so the page holds no parsing. One call per page load (/api/state), one for a document
(/api/doc?path=). Nothing here writes; the actions are board.py's POST routes."""
from __future__ import annotations

import re
from pathlib import Path

STEP_KINDS = (("designs", "design"), ("briefs", "brief"), ("builds", "build"), ("audits", "audit"), ("reviews", "review"), ("notes", "note"))
SEV = ("high", "medium", "low", "info")


def _read(B, r) -> str:
    try:
        return (B.ROOT / r).read_text(encoding="utf-8") if r else ""
    except OSError:
        return ""


def ago(B, t: float) -> str:
    return B.ago(t)


# ---------------------------------------------------------------- where a link or a path points

def inside(B, path: str) -> Path | None:
    """A file inside the project that the dashboard may show (md, html, or an image), else None."""
    try:
        p = (B.ROOT / path.lstrip("/")).resolve()
    except (OSError, ValueError):
        return None
    if not (p.is_relative_to(B.ROOT) and p.is_file()) or {".git", ".venv", "node_modules"} & set(p.relative_to(B.ROOT).parts):
        return None
    return p if p.suffix in (".md", ".html", ".png", ".svg", ".jpg", ".webp", ".gif") else None


def link_target(B, u: str) -> tuple[str | None, str]:
    """(project path, #fragment) for a link as cards and notes write it: /doc/<path>, <path>, or the bare file name of a
    page the project builds (curves.html). (None, fragment) when it points at nothing in the project."""
    path, _, frag = str(u).strip().partition("#")
    if re.match(r"[a-z][a-z0-9+.-]*:", path):
        return None, frag
    path = re.sub(r"^/(doc|raw)/", "", path).lstrip("/")
    for base in (B.ROOT, B.reports_dir()):
        c = (base / path).resolve()
        if path and c.is_relative_to(B.ROOT) and (p := inside(B, B.rel(c))):
            return B.rel(p), frag
    return None, frag


def src_of(B, p: Path) -> str:
    """The URL a page of the project is served at: /doc/<path> where the server shows html as it is, else the report's own URL."""
    r = B.rel(p)
    if p.suffix != ".html":
        return f"/raw/{r}"
    if B.html_doc(p):
        return f"/doc/{r}"
    rd = B.reports_dir().resolve()
    return "/" + p.resolve().relative_to(rd).as_posix() if p.resolve().is_relative_to(rd) else f"/doc/{r}"


# ---------------------------------------------------------------- documents

def kind_of(B, p: Path) -> str:
    q = p.resolve()
    if q.parent == B.WB.resolve():
        return "charter" if p.name == "charter.md" else "workbench"
    for folder, kind in STEP_KINDS:
        if q.parent == (B.WB / folder).resolve():
            return kind
    if q == B.map_path():
        return "map"
    if p.parent == B.ROOT and p.suffix == ".md":
        return "project"
    if q.is_relative_to(B.reports_dir().resolve()):
        return "page"
    return "doc"


def doc_item(B, p: Path, ex: dict, by_work: dict) -> dict:
    r = B.rel(p)
    k = kind_of(B, p)
    st = p.stat()
    w = by_work.get(r)
    return dict(path=r, title=B.doc_title(p), kind=k, type="html" if p.suffix == ".html" else "md", mtime=st.st_mtime,
                ago=ago(B, st.st_mtime), cards=ex.get(p.name, []) if k in ("note", "page", "doc") else [],
                work=w["name"] if w else None,
                summary=B.first_sentence(p) if p.suffix == ".md" and k in ("note", "review", "charter", "project") else "")


def documents(B, doc, ws) -> dict:
    """Every file the owner may want to read, by kind. Explainers come in reading order: by the first card they explain."""
    ex = B.explains(doc)
    order = {d["id"]: i for i, d in enumerate(doc["decisions"])}
    by_work = {}
    for w in ws:
        for k in ("design", "brief", "build", "audit", "thread", "audit_thread"):
            if w.get(k):
                by_work[w[k]] = w
    newest = lambda ps: sorted(ps, key=lambda p: -p.stat().st_mtime)
    items = lambda ps: [doc_item(B, p, ex, by_work) for p in ps]
    out: dict[str, list] = {}
    folder = lambda d, pat="*.md": newest((B.WB / d).glob(pat)) if (B.WB / d).is_dir() else []
    notes = [*folder("notes"), *folder("notes", "*.html")]
    out["notes"] = items(notes)
    pages = newest(B.reports_dir().glob("*.html")) if B.reports_dir().is_dir() else []
    out["pages"] = items(pages)
    # an explainer is a note, or a page of the project that a card links; the order is the first card it explains
    first = lambda x: min((order.get(c, 9999) for c in x["cards"]), default=10000)
    out["explainers"] = sorted([x for x in out["notes"] + out["pages"] if x["cards"] or x["kind"] == "note"], key=lambda x: (first(x), -x["mtime"]))
    for k, d in (("designs", "designs"), ("briefs", "briefs"), ("builds", "builds"), ("audits", "audits"), ("reviews", "reviews")):
        out[k] = items(folder(d))
    out["workbench"] = items(sorted(B.WB.glob("*.md")))
    proj = [p for p in (B.ROOT / "SPEC.md", B.ROOT / "README.md", B.ROOT / "AGENTS.md", B.ROOT / "CLAUDE.md") if p.exists()]
    out["project"] = items(proj)
    mp = B.map_file()
    out["map"] = items([mp]) if mp else []
    pdocs = B.ROOT / "docs"
    own = []
    if pdocs.is_dir() and pdocs.resolve() != B.WB.resolve():
        own = [p for p in newest([*pdocs.glob("*.md"), *pdocs.glob("*.html")]) if not mp or p.resolve() != mp]
    out["projectdocs"] = items(own)
    if mp:
        out["map_age"] = dict(ago=ago(B, mp.stat().st_mtime), changed=len(B.changed_since(mp.stat().st_mtime)))
    return out


def belongs(B, p: Path, doc, ws, ex) -> dict:
    """What a document belongs to: its piece of work (and the files of that work), the cards it cites or explains."""
    r = B.rel(p)
    keys = ("design", "brief", "build", "audit", "thread", "audit_thread")
    w = next((w for w in ws if r in {w.get(k) for k in keys}), None)
    cards = list(ex.get(p.name, []))
    out: dict = dict(work=None, cards=cards, files=[], kind=kind_of(B, p))
    if w:
        out["work"] = dict(name=w["name"], title=w["title"])
        out["files"] = [dict(kind=k, path=w[k], title=B.doc_title(B.ROOT / w[k]), here=w[k] == r) for k in ("design", "brief", "build", "audit") if w.get(k)]
        cards = [c for c in w["ids"]]
    ids = {d["id"] for d in doc["decisions"]}
    out["cards"] = [c for c in dict.fromkeys(cards) if c in ids]
    if out["kind"] == "note" or out["kind"] == "page":
        out["cards"] = [c for c in ex.get(p.name, []) if c in ids]
    return out


def document(B, path: str) -> dict:
    p = inside(B, path)
    if not p or p.suffix not in (".md", ".html"):
        raise FileNotFoundError(path)
    doc, ws = B.load(), B.work()
    ex = B.explains(doc)
    r = B.rel(p)
    out = dict(path=r, title=B.doc_title(p), type="html" if p.suffix == ".html" else "md", mtime=p.stat().st_mtime, ago=ago(B, p.stat().st_mtime),
               belongs=belongs(B, p, doc, ws, ex), src=src_of(B, p))
    if p.suffix == ".md":
        out["text"] = p.read_text(encoding="utf-8")
    # comments: a brief and its audit take comments; the thread is the file the revise session answers in
    parent = p.resolve().parent
    if parent in (B.STEPS["briefs"].resolve(), B.STEPS["audits"].resolve()):
        audit = parent == B.STEPS["audits"].resolve()
        brief = B.STEPS["briefs"] / p.name
        if brief.exists():
            f = B.comments_file(brief, "audit" if audit else "")
            out["comments"] = dict(kind="audit" if audit else "brief", brief=B.rel(brief), state=B.comment_state(brief, "audit" if audit else ""),
                                   thread=B.rel(f) if f.exists() else None)
    return out


# ---------------------------------------------------------------- cards

def figure(B, p: str) -> dict:
    f = B.ROOT / p
    if p.endswith(".svg") and f.is_file():
        return dict(svg=f.read_text(encoding="utf-8"))
    return dict(src=f"/raw/{p}")


def cards_json(B, doc, trails, ws) -> list:
    feeds: dict[str, list[str]] = {}
    for d in doc["decisions"]:
        for x in d.get("depends") or []:
            feeds.setdefault(x, []).append(d["id"])
    out = []
    for d in doc["decisions"]:
        links = []
        for item in d.get("links") or []:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            t, u = item[0], item[1]
            path, frag = link_target(B, u)
            links.append(dict(title=B.plain(t), url=str(u), path=path, frag=frag, explainer=B.is_explainer(str(u))))
        caps = d.get("fig_caps") or []
        figs = [dict(caption=caps[i] if i < len(caps) else "", **figure(B, p)) for i, p in enumerate(d.get("figs") or [])]
        tr = trails.get(d["id"], {})
        out.append(dict(
            id=d["id"], title=d.get("title", ""), name=B.plain(d.get("title", "")), question=d.get("question", ""), why=d.get("why", ""),
            context=d.get("context") or [], options=[dict(key=str(o.get("key")), label=o.get("label", ""), what=o.get("what", ""), leads_to=o.get("leads_to", "")) for o in d.get("options") or []],
            rec=str(d.get("rec", "")), rec_why=d.get("rec_why", ""), challenge=d.get("challenge") or [], stakes=d.get("stakes", "judgment"),
            status=d.get("status", "open"), kept=bool(d.get("kept")), choice=B.choice_text(d) if d.get("choice") else "", group=d.get("group"),
            depends=d.get("depends") or [], feeds=feeds.get(d["id"], []), links=links, figs=figs, rev=d.get("rev", 1),
            supersedes=d.get("supersedes") or [], touches=d.get("touches") or [],
            trail=dict(code=tr.get("code", []), tests=tr.get("tests", []), parts=tr.get("parts", []), audit=tr.get("audit", []), later=tr.get("later", []))))
    return out


# ---------------------------------------------------------------- pieces of work

def L(action, label, arg="", primary=False, hint=""):
    return dict(kind="launch", action=action, arg=arg, label=label, primary=primary, hint=hint)


def G(label, to, primary=False):
    return dict(kind="go", label=label, to=to, primary=primary)


def step_of(B, w, sessions, plan, ad) -> dict | None:
    """What the piece of work needs next: {need: you|start, state, say, actions}, or None when it is finished."""
    b = w["brief"]
    doc_go = lambda r, at="": f"#/doc/{r}" + (f"?at={at}" if at else "")
    if not b:
        return dict(need="start", state="Design written", say="Claude turns the design into the brief you approve.",
                    actions=[L("brief", "Write the brief", w["design"], True), G("Read the design", doc_go(w["design"]))])
    read = G("Read the brief", doc_go(b))
    if not w["approved"]:
        if w["comments"] == "open":
            return dict(need="start", state="Comments waiting", say="Your comments on the brief wait for an answer; a session replies and edits the brief.",
                        actions=[L("revise", "Answer my comments", b, True), read, dict(kind="approve", path=b, label="Approve as it is")])
        return dict(need="you", state="Brief to approve", say="Read the brief, then approve it or comment. Nothing is built before you approve.",
                    actions=[dict(kind="approve", path=b, label="Approve the brief", primary=True), read, G("Comment", doc_go(b, "comment"))])
    if not w["build"]:
        return dict(need="start", state="Approved", say="The brief is approved. A build session does one part.", actions=[L("build", "Build part 1", b, True), read])
    note = G("Build note", doc_go(w["build"]))
    ar = (lambda: G("Read the audit", f"#/work/{w['name']}/audit"))
    nxt = plan["next"]
    n, built = plan["n"], plan["built"]
    resume = B.resuming(_read(B, w["build"]))
    verb = "Resume" if resume else "Continue"
    ask = []
    if w["audit_comments"] == "open":
        ask = [L("revise-audit", "Answer my comments on the audit", b)]
    if nxt:
        k = nxt
        if plan["pending"]:
            return dict(need="start", state="Audit due", say=f"Parts up to {built} are built and the brief plans an audit here, before part {k}.",
                        actions=[L("audit", f"Audit parts up to {built}", b, True), L("build", f"Skip the audit, build part {k}", b), note])
        if plan["fix"]:
            return dict(need="you", state="Audit to settle", say=f"Audited up to part {built}. Say which findings to fix (a comment on the audit), then press Fix. Part {k} comes after.",
                        actions=[ar(), G("Comment on the audit", doc_go(w["audit"], "comment")), L("fix", "Fix what I picked", b, True), L("build", f"{verb} part {k} of {n}", b), *ask])
        if resume:
            act, finishing = B.active_part(_read(B, w["build"]))
            say = f"Part {act} is being finished, then part {k} of {n}." if finishing else f"Part {k} of {n} is half done."
            return dict(need="start", state="Build paused", say=say + " Resume carries on in a fresh session.", actions=[L("build", f"Resume part {k} of {n}", b, True), note])
        return dict(need="start", state="Building", say=f"Part {k} of {n} is next.", actions=[L("build", f"Build part {k} of {n}", b, True), L("audit", "Audit now", b), note])
    if plan["pending"]:
        return dict(need="start", state="Built", say="Every part is built; the last part is always audited.", actions=[L("audit", "Audit", b, True), note])
    if not w["spec"]:
        if plan["fix"]:
            return dict(need="you", state="Audit to settle", say="Say which findings to fix, press Fix, then update the spec.",
                        actions=[ar(), G("Comment on the audit", doc_go(w["audit"], "comment")), L("fix", "Fix what I picked", b, True), L("spec", "Update the spec", b), *ask])
        return dict(need="start", state="Audited and fixed", say="SPEC and README are rewritten to describe what was built.", actions=[L("spec", "Update the spec", b, True), *ask])
    return None


def parts_json(B, w, doc) -> list:
    b = _read(B, w["brief"])
    if not b:
        return []
    note = _read(B, w["build"])
    plist = B.parts(b) or [(1, w["title"])]
    ni = B.note_items(note)
    secs = {int(m[1]): m[2] for m in re.finditer(r"^## Part (\d+)[^\n]*\n(.*?)(?=^## |\Z)", note, re.M | re.S)}
    status = {c["id"]: c.get("status", "open") for c in doc["decisions"]}
    waits = B.waiting(b, status)
    due = set(B.audit_plan(b, None, None)["due"])
    audited = {int(x) for x in re.findall(r"^## Audit after part (\d+)", _read(B, w["audit"]), re.M)}
    dlv, pc = B.delivers(b), B.part_cards(b)
    full = lambda k: bool(ni.get(k)) and all(i[0] for i in ni[k])
    cur = (B.active_part(note)[0] if note else None) or next((k for k, _ in plist if not full(k)), None)
    out = []
    for k, title in plist:
        its = ni.get(k, [])
        st = re.search(r"^Status:\s*(.+)$", secs.get(k, ""), re.M)
        state = "done" if full(k) else "waits" if k in waits else "blocked" if st and "blocked" in st[1].lower() else "now" if k == cur else ""
        planned = [] if its else B.brief_statements(b, k)
        out.append(dict(k=k, title=title, state=state, status=(st[1].strip("* ") if st else ""), delivers=dlv.get(k, []), cards=pc.get(k, []),
                        waits_on=waits.get(k, []), audit_after=k in due, audited=any(a >= k for a in audited) and k in due,
                        done=sum(i[0] for i in its), total=len(its),
                        items=[dict(done=i[0], text=i[1], subs=[dict(done=s[0], text=s[1]) for s in i[2]]) for i in its],
                        planned=planned, model=B.part_line(b, k, "Model")))
    return out


def audits_json(B, w, doc, allf) -> list:
    ad = B.audit_data(w, allf, doc)
    out = []
    for k, d in sorted(ad.items()):
        s = B.audit_stats(d)
        out.append(dict(k=k, covers=d["covers"], date=d["date"], verdict=d["verdict"], picks=sorted(d["picks"]) if d["picks"] is not None else None,
                        status=d["status"], phase=s["phase"], tone=s["cls"], n=s["n"], n_pick=s["n_pick"], n_done=s["n_done"], counts=s["counts"],
                        findings=[{x: f.get(x, "") for x in ("label", "sev", "summary", "body", "o", "change", "test", "defer", "defer_text", "detail", "cards")} for f in d["fs"]],
                        extra=[dict(label=x["label"], text=x["text"], done=x["done"]) for x in d["extra"]]))
    return out


def questions_json(B, w) -> list:
    qs = B.open_questions(w)
    th = B.thread(w) if qs else {}
    out = []
    for q in qs:
        es = th.get(q["q"], [])
        out.append(dict(q=q["q"], more=q["more"], answer=B.answer_of(es), asked=B.asks_open(es), thread=[dict(kind=k, time=t, text=x) for k, t, x in es]))
    return out


def sessions_json(B, ws) -> list:
    out = []
    for w, action, started, label in B.live_sessions(ws):
        s = dict(work=w["name"], title=w["title"], action=action, since=started, label=label, headless=B.headless(action, w["brief"]))
        if action in ("build", "fix"):
            d = B.pulse_data(w["brief"], action)
            s["pulse"] = dict(said=d["said"], what=d["what"], done=d["done"], total=d["total"], line=d["line"], title=d["title"], status=d["status"], repeat=d["repeat"])
        out.append(s)
    return out


def work_json(B, w, doc, allf, sessions) -> dict:
    rd = lambda r: _read(B, r) or None
    plan = B.audit_plan(rd(w["brief"]) or "", rd(w["build"]), rd(w["audit"])) if w["brief"] else None
    mine = [s for s in sessions if s["work"] == w["name"]]
    nodes = [dict(kind="design", path=w["design"]), dict(kind="brief", path=w["brief"], note="approved " + w["approved"] if w["approved"] else "to approve"),
             dict(kind="build", path=w["build"]), dict(kind="audit", path=w["audit"]), dict(kind="spec", path=None, note=w["spec"] or "")]
    for n in nodes:
        n["title"] = B.doc_title(B.ROOT / n["path"]) if n.get("path") else ""
    built, n_parts = B.part_count(w)
    ad = audits_json(B, w, doc, allf)
    step = step_of(B, w, mine, plan, ad) if plan is not None or not w["brief"] else None
    if step is not None and (last := B.last_session(w)):
        a, sid, t = last
        step["actions"].append(dict(kind="launch", action="resume", arg=f"{a}:{w['brief']}", label=f"Reopen the {a} session",
                                    hint=f"{B.agent_name()} --resume {sid}"))
    return dict(name=w["name"], title=w["title"], design=w["design"], brief=w["brief"], build=w["build"], audit=w["audit"], approved=w["approved"], spec=w["spec"],
                comments=w["comments"], thread=w["thread"], audit_comments=w["audit_comments"], audit_thread=w["audit_thread"], cards=[c for c in w["ids"] if c in {d["id"] for d in doc["decisions"]}],
                nodes=nodes, built=built, n_parts=n_parts, plan=plan, step=step, sessions=mine, parts=parts_json(B, w, doc), audits=ad,
                questions=questions_json(B, w), finished=step is None and bool(w["spec"]),
                updated=max((B.ROOT / x).stat().st_mtime for x in (w["design"], w["brief"], w["build"], w["audit"]) if x))


# ---------------------------------------------------------------- the whole state

def stages_json(B, doc) -> list:
    out = []
    later = B.later_heading(doc)
    for title, items in B.stages(doc):
        states = B.stage_states(title, items)
        out.append(dict(title=title, later=title == later, items=[dict(done=d, text=t, state=s) for (d, t), s in zip(items, states)]))
    return out


def phase_of(B, doc, ws, stages) -> list:
    """The five phases of the workflow with a line each about where the project stands; cur marks the one the work is in."""
    cards = doc["decisions"]
    drafts = sum(c.get("status") == "draft" for c in cards)
    openc = sum(c.get("status", "open") == "open" for c in cards)
    real = [s for s in stages if not s["later"]]
    framed = bool(real) and (B.ROOT / "SPEC.md").exists()
    live = [w for w in ws if w["brief"] and not w["spec"]]
    unapproved = [w for w in ws if not w["brief"] or not w["approved"]]
    building = [w for w in live if w["approved"]]
    closing = [w for w in ws if w["build"] and not w["spec"] and (B.part_count(w)[0] == B.part_count(w)[1])]
    cur = ("frame" if not framed else "decide" if drafts or openc else "plan" if unapproved else "build" if building else "close" if closing else "")
    line = {
        "frame": "Done once per project." if framed else "Not yet: purpose, stages and the first questions.",
        "decide": f"{drafts} proposed, {openc} open, {sum(c.get('status') == 'decided' for c in cards)} decided" if cards else "No questions yet.",
        "plan": (f"{len(unapproved)} to approve" if unapproved else "Nothing waits for approval."),
        "build": (f"{len(building)} in progress" if building else "Nothing being built."),
        "close": (f"{len(closing)} to close" if closing else "Nothing waits to be closed."),
    }
    return [dict(id=i, title=t, line=line[i], cur=i == cur) for i, t in (("frame", "Frame"), ("decide", "Decide"), ("plan", "Plan"), ("build", "Build"), ("close", "Close"))]


def todo_json(B, doc, works, stages, sessions) -> list:
    cards = doc["decisions"]
    drafts = [d for d in cards if d.get("status") == "draft"]
    kept = [d for d in drafts if d.get("kept")]
    fresh = [d for d in drafts if not d.get("kept")]
    opened = [d for d in cards if d.get("status", "open") == "open"]
    out = []
    real = [s for s in stages if not s["later"]]
    if not real:
        out.append(dict(need="start", title="Frame the project", say="Claude asks what it is for, cuts it into stages and puts the first questions to you.", actions=[L("frame", "Frame the project", "", True)]))
    if B.INBOX.exists():
        out.append(dict(need="start", title="Your marks are waiting to be recorded", say=f"Sent {B.ago(B.INBOX.stat().st_mtime)}. Record applies them to the cards, SPEC and README.",
                        actions=[L("record", "Record them", "", True), G("Read what I sent", f"#/doc/{B.rel(B.INBOX)}")]))
    if fresh:
        out.append(dict(need="you", title=f"{len(fresh)} proposed question{'s' if len(fresh) != 1 else ''} to keep or drop", say="Only the ones you keep are researched.",
                        ids=[d["id"] for d in fresh], actions=[G("Go through them", "#/cards?show=draft", True)]))
    if kept:
        out.append(dict(need="start", title=f"{len(kept)} kept question{'s' if len(kept) != 1 else ''} to research", say="Claude writes an explainer for each, with options and a recommendation, and has it challenged.",
                        ids=[d["id"] for d in kept], actions=[L("research", "Research them", " ".join(d["id"] for d in kept), True)]))
    if opened:
        out.append(dict(need="you", title=f"{len(opened)} choice{'s' if len(opened) != 1 else ''} wait for you", say="Read each explainer, then choose.",
                        ids=[d["id"] for d in opened], actions=[G("Go through them", "#/cards?show=open", True)]))
    for w in works:
        if w["step"]:
            out.append(dict(need=w["step"]["need"], title=w["title"], state=w["step"]["state"], say=w["step"]["say"], work=w["name"], actions=w["step"]["actions"]))
    undesigned = [d["id"] for d in cards if d.get("status") == "decided" and not any(d["id"] in x["cards"] for x in works)]
    if undesigned and not drafts and not opened and not any(w["step"] for w in works):
        out.append(dict(need="start", title=f"{len(undesigned)} decided card{'s' if len(undesigned) != 1 else ''} not in any design yet", say="Claude plans where each piece goes, and an independent agent reviews the plan.",
                        ids=undesigned, actions=[L("design", "Write the design", " ".join(undesigned), True)]))
    if not out and not sessions:                       # nothing waits and nothing runs: always offer the one next step
        nxt = next((s for s in real if s["items"] and not all(i["done"] for i in s["items"])), None)
        if nxt:
            todo = [i["text"] for i in nxt["items"] if not i["done"]]
            area = re.sub(r"[^\w .,:/'?()+=-]", " ", nxt["title"] + ": " + "; ".join(todo))
            area = re.sub(r" {2,}", " ", area)[:400].rstrip()
            out.append(dict(need="start", title=f"Next stage: {nxt['title']}", say=f"{len(todo)} of its {len(nxt['items'])} items are not done and no question or piece of work covers them yet. A scope session turns them into the questions to decide.",
                            actions=[L("scope", "Scope this stage", area, True)]))
        elif real:
            out.append(dict(need="start", title="Every stage is done", say="Frame the next one: what it is for, its items and its first questions.", actions=[L("frame", "Frame a new stage", "", True)]))
    return out


def state(B) -> dict:
    B.locate()
    doc = B.load()
    ws = B.work()
    trails = B.trails_cached(doc)
    allf = trails.get("_findings", [])
    sessions = sessions_json(B, ws)
    works = [work_json(B, w, doc, allf, sessions) for w in ws]
    stages = stages_json(B, doc)
    inbox = None
    if B.INBOX.exists():
        inbox = dict(text=B.INBOX.read_text(encoding="utf-8"), ago=B.ago(B.INBOX.stat().st_mtime))
    g = B.git()
    b = doc["board"]
    return dict(
        key=key(B), project=dict(name=B.ROOT.name, root=B.wbrel(), branch=g["branch"], dirty=g["dirty"], last=g["last"], port=B.PORT),
        board=dict(title=b.get("title", ""), lede=b.get("lede", "")), groups=[dict(id=x.get("id"), title=x.get("title", ""), lede=x.get("lede", "")) for x in doc["groups"]],
        cards=cards_json(B, doc, trails, ws), works=works, stages=stages, phases=phase_of(B, doc, ws, stages), sessions=sessions,
        todo=todo_json(B, doc, works, stages, sessions), inbox=inbox, docs=documents(B, doc, ws), later=B.later_heading(doc),
        counts=housekeeping(B, doc))


def housekeeping(B, doc) -> dict:
    later = next((items for t, items in B.stages(doc) if t == B.later_heading(doc)), [])
    return dict(later_open=sum(not d for d, _ in later))


def key(B) -> str:
    """Changes whenever a file the page shows changes (or a session's pulse): the page polls this and reloads the state."""
    paths = [B.ROOT / "README.md", B.ROOT / "SPEC.md", B.YAML, B.INBOX, B.ROOT / ".git" / "HEAD", B.STATE / "running", B.STATE / "idle", B.STATE / "pulse",
             B.STATE / "answers", B.WB / "notes", B.WB / "charter.md", B.map_path(),
             *(B.STATE / "running").glob("*"), *(B.STATE / "pulse").glob("*"), *(B.STATE / "answers").glob("*"),
             *(p for d in (*B.STEPS.values(), B.COMMENTS, B.WB / "reviews", B.WB / "notes") for p in d.glob("*")), *B.reports_dir().glob("*.html")]
    return str(hash(tuple((str(p), p.stat().st_mtime) for p in paths if p.exists())))
