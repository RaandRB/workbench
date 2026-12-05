// workbench: one page, hash routes, JSON from /api/state. Files are the memory; this only reads and sends.
import { richEl, mdEl, docView, KIND } from "./read.js";

// ---- small helpers
export function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (v === true) e.setAttribute(k, k.startsWith("aria-") ? "true" : "");
    else e.setAttribute(k, v);
  }
  const add = k => { if (Array.isArray(k)) k.forEach(add); else if (k != null && k !== false && k !== "") e.append(k.nodeType ? k : document.createTextNode(String(k))); };
  kids.forEach(add);
  return e;
}
export async function api(url, body) {
  const post = body !== undefined;
  const r = await fetch(url, post ? { method: "POST", body: typeof body === "string" ? body : JSON.stringify(body) } : {});
  const t = await r.text();
  if (!r.ok) throw new Error(t || r.statusText);
  return (r.headers.get("content-type") || "").includes("json") ? JSON.parse(t) : t;
}
export function toast(msg, bad) {
  const t = h("div", { class: "toast" + (bad ? " bad" : "") }, msg);
  $("toasts").append(t); setTimeout(() => t.remove(), bad ? 9000 : 5000);
}
export const go = (to, replace) => { const u = "#" + to; if (replace) location.replace(u); else location.hash = u; };
const $ = id => document.getElementById(id);
const plural = (n, a, b) => n + " " + (n === 1 ? a : b || a + "s");
const ago = t => { const s = Date.now() / 1000 - t; return s < 90 ? "just now" : s < 5400 ? Math.round(s / 60) + " min ago" : s < 129600 ? Math.round(s / 3600) + " h ago" : Math.round(s / 86400) + " days ago"; };
const idChip = (id, cls) => h("a", { class: "id" + (cls ? " " + cls : ""), href: "#/cards/" + id }, id);

// ---- state
let S = null, pending = false;
const view = () => $("main");
async function refresh(force) {
  S = await api("/api/state");
  S.byId = Object.fromEntries(S.cards.map(c => [c.id, c]));
  nav(); render();
}
setInterval(async () => {
  if (!S || document.hidden) return;
  try {
    const k = await api("/api/key");
    if (k === S.key) return;
    const quiet = document.activeElement?.matches("input,textarea") || $("dlg").open || route().path[0] === "doc";
    S = await api("/api/state"); S.byId = Object.fromEntries(S.cards.map(c => [c.id, c]));
    nav();
    if (quiet) pending = true; else render();
  } catch { /* the board was stopped: keep what is shown */ }
}, 3000);
document.addEventListener("focusout", () => { if (pending) setTimeout(() => { if (pending && !document.activeElement?.matches("input,textarea") && !$("dlg").open) { pending = false; render(); } }, 400); });

// ---- who acts: you (vermilion), a Claude session you start (blue), the independent checker (green)
const actOf = t => t.need === "you" ? "you" : t.actions?.some(a => a.kind === "launch" && ["audit"].includes(a.action) && a.primary) ? "checker" : "claude";

// ---- marks: what you choose waits here until you send it
const mkKey = () => "wb.marks." + S.project.root + "/" + S.project.name;
const marks = () => { try { return JSON.parse(localStorage.getItem(mkKey()) || "{}"); } catch { return {}; } };
function setMark(id, patch) {
  const all = marks(), m = { ...(all[id] || {}), ...patch };
  for (const k of Object.keys(m)) if (!m[k]) delete m[k];
  if (Object.keys(m).length) all[id] = m; else delete all[id];
  localStorage.setItem(mkKey(), JSON.stringify(all));
}
const markCount = () => Object.keys(marks()).length;
function sendDialog() {
  const all = marks(), d = $("dlg");
  const lines = Object.entries(all).map(([id, m]) => {
    const c = S.byId[id], o = c?.options.find(o => o.key === m.pick);
    return id + (c ? " (" + c.name + ")" : "") + ": " + [m.pick && "CHOICE " + m.pick + (o ? " (" + o.label.replace(/<[^>]+>/g, "") + ")" : ""), m.keep && m.keep.toUpperCase(), m.note && "Note: " + m.note].filter(Boolean).join(". ");
  });
  const extra = h("textarea", { rows: 3, placeholder: "A new question, or anything else for the record step" });
  const compose = () => [lines.length ? lines.join("\n") : "", extra.value.trim() && "\nQuestions to add / other notes:\n" + extra.value.trim()].filter(Boolean).join("\n");
  d.replaceChildren(h("div", { class: "dlg" }, h("h2", {}, "Send your marks"),
    h("p", { class: "muted", style: "margin:0" }, "They go to the inbox. Nothing in the project changes until you start Record."),
    h("div", { class: "sendlist" }, lines.length ? lines.join("\n") : "No marks yet; you can still send a note."), h("label", { class: "field" }, "Add a question or a note", extra),
    h("div", { class: "actions" },
      h("button", { class: "btn you", onclick: async () => {
        const text = compose(); if (!text.trim()) return;
        try { await api("/inbox", text); localStorage.removeItem(mkKey()); d.close(); toast("Sent. Start Record from Home to apply it."); await refresh(); go("/"); } catch (e) { toast(e.message, true); }
      } }, "Send to the inbox"), h("button", { class: "btn", onclick: () => d.close() }, "Keep editing"))));
  d.showModal();
}
const sendBar = () => {
  const n = markCount(); if (!n && !S.inbox) return "";
  return h("div", { class: "chooser" }, h("div", { class: "chooser-in" }, h("b", {}, n ? plural(n, "mark") + " not sent" : "Marks sent, waiting to be recorded"),
    h("span", { class: "muted" }, n ? "Choose on as many cards as you like, then send them together." : S.inbox.ago), h("span", { style: "flex:1" }),
    n ? h("button", { class: "btn you", onclick: sendDialog }, "Review and send") : h("a", { class: "btn", href: "#/" }, "Go to Record")));
};

// ---- actions: the buttons of a step
function action(a) {
  if (a.kind === "go") return h("a", { class: "btn" + (a.primary ? " primary" : ""), href: a.to }, a.label);
  if (a.kind === "approve") return h("button", { class: "btn" + (a.primary ? " you" : ""), onclick: () => confirmDialog("Approve this brief?", "This writes an Approved: line into the brief. Nothing is built before you do, and it is your one formal sign-off.", "Approve", async () => {
    try { await api("/approve", { path: a.path }); toast("Approved."); await refresh(); } catch (e) { toast(e.message, true); }
  }) }, a.label);
  return h("button", { class: "btn" + (a.primary ? " primary" : ""), title: a.hint || "Opens a terminal with a new Claude session", onclick: async e => {
    const b = e.currentTarget; b.disabled = true;
    try { toast(await api("/launch", { action: a.action, arg: a.arg || "" })); setTimeout(refresh, 1200); } catch (x) { toast(x.message, true); }
    b.disabled = false;
  } }, a.label);
}
function confirmDialog(title, text, yes, fn) {
  const d = $("dlg");
  d.replaceChildren(h("div", { class: "dlg" }, h("h2", {}, title), h("p", {}, text), h("div", { class: "actions" },
    h("button", { class: "btn you", onclick: () => { d.close(); fn(); } }, yes), h("button", { class: "btn", onclick: () => d.close() }, "Cancel"))));
  d.showModal();
}

// ---- top bar
const SUN = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON = '<svg viewBox="0 0 24 24"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z"/></svg>';
function nav() {
  const r = route().path[0] || "", n = S.todo.filter(t => t.need === "you").length;
  const open = S.cards.filter(c => c.status !== "decided").length, live = S.works.filter(w => !w.finished).length;
  const item = (to, key, label, c, hot) => h("a", { href: "#/" + to, "aria-current": r === key ? "page" : null }, label, c ? h("span", { class: "count" + (hot ? "" : " quiet") }, c) : "");
  const theme = h("button", { class: "iconbtn", title: "Light or dark", "aria-label": "Switch between light and dark", onclick: () => {
    const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t; localStorage.setItem("wb.theme", t); nav();
  } });
  theme.innerHTML = document.documentElement.dataset.theme === "dark" ? SUN : MOON;
  $("top").replaceChildren(
    h("a", { class: "brand", href: "#/" }, h("i"), h("b", {}, "workbench"), h("span", {}, S.project.name)),
    h("nav", { class: "nav" }, item("", "", "Home", n, true), item("cards", "cards", "Decisions", open, true), item("work", "work", "Work", live, false), item("docs", "docs", "Documents")),
    h("div", { class: "top-r" }, S.sessions.length ? h("a", { class: "live-pill", href: "#/work/" + S.sessions[0].work }, h("span", { class: "dot" }), plural(S.sessions.length, "session"), " running") : "", theme));
  document.title = (n ? "(" + n + ") " : "") + S.project.name + " - workbench";
}

// ---- routing
function route() {
  const [p, q] = location.hash.replace(/^#\/?/, "").split("?");
  return { path: p.split("/").filter(Boolean).map(decodeURIComponent), q: new URLSearchParams(q || ""), raw: p };
}
let lastRoute = "";
async function render() {
  if (!S) return;
  const r = route(), m = view(), y = scrollY, same = r.raw === lastRoute.split("?")[0];
  lastRoute = location.hash;
  const [a, b] = r.path;
  try {
    if (!a) page(m, home());
    else if (a === "cards") page(m, b ? await cardPage(b, r.q) : decisions(r.q), !!b && r.q.get("tab") > 0);
    else if (a === "work") page(m, b ? workPage(b) : workIndex());
    else if (a === "docs") page(m, docsPage());
    else if (a === "doc") { await docView(r.path.slice(1).join("/"), r.q.get("at"), m); }
    else page(m, h("div", { class: "sheet empty" }, "No such page. ", h("a", { href: "#/" }, "Home")));
  } catch (e) { console.error(e); m.replaceChildren(h("div", { class: "sheet pad" }, h("b", {}, "Something went wrong showing this page: "), e.message)); }
  nav();
  if (same) scrollTo(0, y); else if (!r.q.get("at")) scrollTo(0, 0);
}
const page = (m, el) => m.replaceChildren(...[el].flat(Infinity).filter(Boolean));
addEventListener("hashchange", render);

// ---- shared pieces
const crumbs = (...c) => h("div", { class: "crumbs" }, c.flatMap((x, i) => [i ? h("span", { class: "sep" }, "/") : "", typeof x === "string" ? x : x]));
const head = (title, lead) => h("div", {}, h("h1", { class: "display" }, title), lead ? h("p", { class: "lead" }, lead) : "");
function legend() {
  return h("div", { class: "legend" }, h("span", { class: "you" }, "waits for you"), h("span", { class: "claude" }, "a Claude session you start"), h("span", { class: "checker" }, "the independent checker"));
}
const explainersOf = c => c.links.filter(l => l.path && l.explainer);
const sinceOf = s => typeof s === "number" ? ago(s) : String(s || "");
function sessionBox(s) {
  const p = s.pulse, pct = p && p.total ? Math.round(100 * p.done / p.total) : 0;
  return h("div", { class: "sheet live act claude" }, h("div", { class: "live-top" }, h("span", { class: "dot", style: "color:var(--claude)" }), h("b", {}, s.action[0].toUpperCase() + s.action.slice(1)), h("a", { href: "#/work/" + s.work }, s.title), h("span", { class: "muted" }, sinceOf(s.since)),
    s.headless ? h("span", { class: "chip" }, "no terminal") : ""),
    p ? [h("div", {}, p.title ? h("b", {}, p.title + ". ") : "", p.what || p.line || ""), p.total ? h("div", { class: "bar" }, h("i", { style: "width:" + pct + "%" })) : "", p.said ? h("div", { class: "muted" }, "Says: " + p.said) : ""] : "");
}
function todoItem(t) {
  const c = actOf(t);
  return h("div", { class: "sheet todo-item act " + c }, h("div", {},
    h("h3", {}, t.title, t.state ? h("span", { class: "chip " + c }, t.state) : ""), h("p", {}, t.say),
    t.ids ? h("div", { class: "ids" }, t.ids.slice(0, 24).map(i => idChip(i)), t.ids.length > 24 ? h("span", { class: "muted" }, "+" + (t.ids.length - 24)) : "") : "",
    t.work ? h("div", { class: "ids" }, h("a", { href: "#/work/" + t.work }, "Open the piece of work")) : ""),
    h("div", { class: "actions" }, t.actions.map(action)));
}

// ---- home
function home() {
  const you = S.todo.filter(t => t.need === "you"), start = S.todo.filter(t => t.need !== "you");
  const toRead = S.docs.explainers.filter(x => x.cards.some(i => S.byId[i] && S.byId[i].status !== "decided")).slice(0, 5);
  const g = S.project;
  return [
    head(g.name, "On branch " + g.branch + (g.dirty ? ", " + plural(g.dirty, "file") + " changed" : ", nothing uncommitted") + (g.last ? ". Last commit: " + g.last : ".")),
    S.sessions.length ? h("div", { class: "sec" }, h("h2", {}, "Running now"), h("div", { class: "todo" }, S.sessions.map(sessionBox))) : "",
    h("section", { class: "sec" }, h("h2", {}, "What needs you", h("small", {}, you.length ? you.length + " to do" : "")),
      you.length ? h("div", { class: "todo" }, you.map(todoItem)) : h("div", { class: "sheet clear" }, S.todo.length ? "Nothing waits for you. Claude can work on the steps below." : "All clear."), legend()),
    start.length ? h("section", { class: "sec" }, h("h2", {}, "Ready to start", h("small", {}, "each opens a fresh Claude session in a terminal")), h("div", { class: "todo" }, start.map(todoItem))) : "",
    scopeForm(),
    toRead.length ? h("section", { class: "sec" }, h("h2", {}, "To read before you choose"), h("div", { class: "sheet" }, h("ul", { class: "dl" }, toRead.map(x => docRow(x, 0))))) : "",
    h("section", { class: "sec" }, h("h2", {}, "Where the project stands"), h("p", { class: "sec-note" }, "Frame once, then decide, plan and build round by round; close writes the spec as built."),
      h("div", { class: "phases sheet" }, S.phases.map(p => h("div", { class: "phase" + (p.cur ? " cur" : "") }, h("h3", {}, p.title), h("p", {}, p.line)))),
      stages()),
  ];
}
function scopeForm() {
  const inp = h("input", { type: "text", placeholder: "An area to scope, in your own words", "aria-label": "Area to scope", style: "flex:1;min-width:220px" });
  const go1 = async () => { const t = inp.value.trim(); if (!t) return; try { toast(await api("/launch", { action: "scope", arg: t })); inp.value = ""; } catch (x) { toast(x.message, true); } };
  inp.addEventListener("keydown", e => { if (e.key === "Enter") go1(); });
  return h("section", { class: "sec" }, h("h2", {}, "Scope something else"), h("p", { class: "sec-note" }, "Name an area and Claude proposes the questions to decide for it."),
    h("div", { class: "scopeform" }, inp, h("button", { class: "btn you", onclick: go1 }, "Scope it")));
}
function stages() {
  if (!S.stages.length) return h("div", { class: "sheet empty stagebox" }, "No stages yet. Frame the project to write them.");
  return h("div", { class: "sheet stagebox" }, S.stages.map(s => {
    const n = s.items.length, d = s.items.filter(i => i.done).length, closed = s.later || (n && d === n);
    const headRow = h("div", { class: "stage-h" }, h("h3", {}, s.title), s.later ? h("span", { class: "chip" }, "deferred, " + (n - d) + " open") : h("span", { class: "muted" }, d + " of " + n),
      !s.later && n ? h("div", { class: "meter" }, h("i", { style: "width:" + 100 * d / n + "%" })) : "");
    const list = h("ul", { class: "items" }, s.items.map(i => h("li", { class: i.state || (i.done ? "done" : "") }, h("span", {}, i.text))));
    return closed ? h("details", { class: "stage" }, h("summary", {}, headRow), list) : h("div", { class: "stage" }, headRow, list);
  }));
}

// ---- decisions
const STATUS = { open: "To decide", draft: "Proposed", decided: "Decided" };
function decisions(q) {
  const counts = { open: 0, draft: 0, decided: 0 };
  S.cards.forEach(c => counts[c.status] = (counts[c.status] || 0) + 1);
  const show = q.get("show") || (counts.open ? "open" : counts.draft ? "draft" : "all");
  const list = S.cards.filter(c => show === "all" || c.status === show);
  const tab = (k, label, n) => h("a", { class: "tab" + (show === k ? " on" : ""), href: "#/cards?show=" + k }, label, h("span", { class: "count quiet" }, n));
  const groups = [...S.groups, { id: null, title: "Other" }];
  const mk = marks();
  const body = groups.map(g => {
    const cs = list.filter(c => (c.group || null) === (g.id || null) || (!g.id && !S.groups.some(x => x.id === c.group)));
    if (!cs.length) return "";
    return h("section", {}, h("div", { class: "group-h" }, h("h2", {}, g.title), h("span", { class: "muted" }, plural(cs.length, "card"))), g.lede ? h("p", { class: "sec-note" }, g.lede) : "",
      h("div", { class: "sheet" }, cs.map(c => cardRow(c, mk[c.id]))));
  });
  return [
    head("Decisions", S.board.lede || "Each card is one question: what it is, the options, what Claude recommends and why. Your choices wait here until you send them."),
    h("div", { class: "tabs" }, tab("open", "To decide", counts.open), tab("draft", "Proposed", counts.draft), tab("decided", "Decided", counts.decided), tab("all", "All", S.cards.length)),
    list.length ? body : h("div", { class: "sheet empty", style: "margin-top:20px" }, S.cards.length ? "No cards in this list." : "No questions yet. Frame the project and Claude proposes the first ones."),
    sendBar(),
  ];
}
function cardRow(c, m) {
  const ex = explainersOf(c);
  return h("div", { class: "crow" + (m ? " mine" : "") }, h("a", { class: "id " + (c.status === "draft" ? "draft" : c.status === "open" ? "open" : ""), href: "#/cards/" + c.id }, c.id),
    h("a", { class: "ttl", href: "#/cards/" + c.id, style: "text-decoration:none;color:inherit" }, c.name),
    h("div", { class: "side" }, h("span", { class: "chip " + (c.status === "open" ? "you" : "") }, STATUS[c.status] || c.status), c.stakes === "high" ? h("span", { class: "chip bad" }, "high stakes") : ""),
    h("div", { class: "q" }, c.status === "decided" && c.choice ? "Decided: " + c.choice : c.question.replace(/<[^>]+>/g, "")),
    h("div", { class: "read" }, ex.slice(0, 2).map(l => h("a", { href: "#/cards/" + c.id + "?tab=" + (1 + ex.indexOf(l)) }, "Read: " + l.title)),
      m ? h("span", { class: "mark" }, "Your mark: " + [m.pick && "choose " + m.pick, m.keep, m.note && "note"].filter(Boolean).join(", ")) : ""));
}

// ---- one card
async function cardPage(id, q) {
  const c = S.byId[id];
  if (!c) return h("div", { class: "sheet empty" }, "No card " + id + ". ", h("a", { href: "#/cards" }, "All cards"));
  const ex = explainersOf(c), tab = Math.min(+q.get("tab") || 0, ex.length);
  const idx = S.cards.findIndex(x => x.id === id), same = S.cards.filter(x => x.status === c.status);
  const nb = (d, label) => { const o = S.cards[idx + d]; return o ? h("a", { class: "btn small", href: "#/cards/" + o.id, title: o.name }, label) : ""; };
  const tabs = h("div", { class: "tabs" }, h("a", { class: "tab" + (tab === 0 ? " on" : ""), href: "#/cards/" + id }, "The decision"),
    ex.map((l, i) => h("a", { class: "tab" + (tab === i + 1 ? " on" : ""), href: "#/cards/" + id + "?tab=" + (i + 1) }, "Explainer: " + l.title)));
  const top = h("div", { class: "cardhead" }, crumbs(h("a", { href: "#/cards" }, "Decisions"), id),
    h("div", { class: "actions" }, h("span", { class: "id " + (c.status === "draft" ? "draft" : c.status === "open" ? "open" : "") }, c.id), h("span", { class: "chip " + (c.status === "open" ? "you" : "") }, STATUS[c.status]),
      c.stakes === "high" ? h("span", { class: "chip bad" }, "high stakes") : "", h("span", { class: "cardnav" }, nb(-1, "Previous"), nb(1, "Next"))),
    h("h1", {}, c.name), Object.assign(richEl(c.question, "p"), { className: "rich q" }));
  const out = [top, ex.length || true ? tabs : ""];
  if (tab > 0) {
    const l = ex[tab - 1], host = h("div", { style: "margin-top:20px" });
    out.push(host);
    await docView(l.path, l.frag, host, { comment: false });
  } else out.push(decisionBody(c, ex));
  out.push(chooser(c));
  return out;
}
function decisionBody(c, ex) {
  const m = marks()[c.id] || {};
  const body = h("div", { style: "margin-top:20px" });
  if (c.status === "decided") body.append(h("div", { class: "banner" }, h("span", {}, h("b", {}, "Decided: "), c.choice)));
  if (c.status === "draft") body.append(h("div", { class: "banner" }, h("span", {}, h("b", {}, c.kept ? "Kept: " : "Proposed: "), c.kept ? "this question is waiting to be researched." : "keep it to have Claude research it, or drop it.")));
  if (ex.length) body.append(h("div", { class: "banner", style: "background:var(--sheet-2)" }, h("span", {}, "Claude's explainer for this question: "), h("span", { class: "actions" }, ex.map((l, i) => h("a", { class: "btn small primary", href: "#/cards/" + c.id + "?tab=" + (i + 1) }, l.title)))));
  const sec = (t, ...k) => h("section", { class: "sec" }, h("h2", {}, t), ...k);
  if (c.why) body.append(sec("Why it matters", richEl(c.why)));
  if (c.context.length) body.append(sec("What is known", h("ul", { class: "prose" }, c.context.map(x => h("li", {}, richEl(x, "span"))))));
  if (c.options.length) {
    body.append(sec("The options", h("div", { class: "opts", role: "radiogroup", "aria-label": "Options" }, c.options.map(o => h("div", { class: "opt" + (m.pick === o.key ? " picked" : ""), role: "radio", "aria-checked": m.pick === o.key, tabindex: 0, onclick: () => { setMark(c.id, { pick: m.pick === o.key ? "" : o.key }); render(); }, onkeydown: e => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); e.currentTarget.click(); } } },
      h("span", { class: "k" }, o.key), h("span", { class: "l" }, richEl(o.label, "span"), c.rec === o.key ? h("span", { class: "rec" }, "recommended") : ""),
      h("span", { class: "w" }, richEl(o.what)), o.leads_to ? h("span", { class: "lead-to" }, "Leads to: ", richEl(o.leads_to, "span")) : "")))));
    if (c.rec) body.append(h("div", { class: "callout" }, h("h4", {}, "Claude recommends " + c.rec), c.rec_why ? richEl(c.rec_why) : ""));
  }
  if (c.challenge.length) body.append(h("div", { class: "callout", style: "border-color:var(--warn);background:var(--sheet-2)" }, h("h4", { style: "color:var(--warn)" }, "What the independent challenger said"), h("ul", {}, c.challenge.map(x => h("li", {}, richEl(x, "span"))))));
  if (c.figs.length) body.append(h("div", { class: "figs" }, c.figs.map(f => h("figure", {}, f.caption ? h("figcaption", {}, richEl(f.caption)) : "", figEl(f)))));
  const rel = [[c.depends, "Depends on"], [c.feeds, "Feeds"], [c.supersedes, "Supersedes"]].filter(x => x[0].length);
  const others = c.links.filter(l => !(l.path && l.explainer));
  if (rel.length || others.length) body.append(sec("Connected", rel.map(([ids, t]) => h("p", {}, h("b", {}, t + ": "), ids.map(i => S.byId[i] ? idChip(i) : i).flatMap(x => [x, " "]))),
    others.length ? h("ul", {}, others.map(l => h("li", {}, l.path ? h("a", { href: "#/doc/" + l.path + (l.frag ? "?at=" + l.frag : "") }, l.title) : h("a", { href: l.url, target: "_blank", rel: "noopener" }, l.title)))) : ""));
  const t = c.trail, any = t.code.length + t.tests.length + t.parts.length + t.audit.length + t.later.length;
  if (c.status === "decided" && any) body.append(sec("What came of it", h("div", { class: "trail sheet pad" }, [["Parts", t.parts], ["Code", t.code], ["Tests", t.tests], ["Audit findings", t.audit], ["Deferred", t.later]].filter(x => x[1].length)
    .map(([k, v]) => h("div", {}, h("h4", {}, k), h("ul", {}, v.slice(0, 12).map(x => h("li", {}, typeof x === "string" ? x : x.text || x.label || x.name || JSON.stringify(x)))))))));
  return body;
}
function figEl(f) {
  return h("img", { src: f.svg ? "data:image/svg+xml;utf8," + encodeURIComponent(f.svg) : f.src, alt: "" });
}
function chooser(c) {
  const m = marks()[c.id] || {};
  const bar = h("div", { class: "chooser" });
  const sendBtn = h("button", { class: "btn you", disabled: !markCount(), onclick: sendDialog }, markCount() ? "Send " + plural(markCount(), "mark") : "Nothing to send");
  const note = h("input", { type: "text", value: m.note || "", placeholder: c.status === "decided" ? "Question this decision, or ask something" : "A note, a doubt, or your own answer", "aria-label": "Note on " + c.id, style: "flex:1;min-width:200px",
    oninput: e => { setMark(c.id, { note: e.target.value.trim() }); sendBtn.disabled = !markCount(); sendBtn.textContent = markCount() ? "Send " + plural(markCount(), "mark") : "Nothing to send"; } });
  const choices = c.status === "draft" ? ["keep", "drop"].map(k => h("button", { class: "pickbtn", "aria-pressed": m.keep === k, onclick: () => { setMark(c.id, { keep: m.keep === k ? "" : k }); render(); } }, k === "keep" ? "Keep" : "Drop"))
    : c.status === "open" ? c.options.map(o => h("button", { class: "pickbtn" + (c.rec === o.key ? " rec-k" : ""), "aria-pressed": m.pick === o.key, title: o.label.replace(/<[^>]+>/g, ""), onclick: () => { setMark(c.id, { pick: m.pick === o.key ? "" : o.key }); render(); } }, o.key)) : [];
  const n = markCount(), idx = S.cards.findIndex(x => x.id === c.id);
  const nextOpen = S.cards.slice(idx + 1).find(x => x.status === c.status);
  bar.append(h("div", { class: "chooser-in" }, h("b", {}, c.id), choices.length ? h("div", { class: "opts-s" }, choices) : "", note,
    nextOpen ? h("a", { class: "btn small", href: "#/cards/" + nextOpen.id }, "Next " + (STATUS[c.status] || "").toLowerCase()) : "",
    sendBtn));
  return bar;
}

// ---- work
const NODE = { design: "Design", brief: "Brief", build: "Build note", audit: "Audit", spec: "Spec" };
function pipeline(w) {
  const done = { design: !!w.design, brief: !!w.approved, build: w.built > 0 && w.built >= w.n_parts, audit: !!w.audits.length, spec: !!w.spec };
  const now = w.step ? { Design: "", "Design written": "brief", "Brief to approve": "brief", "Comments waiting": "brief", Approved: "build", Building: "build", "Build paused": "build", "Audit due": "audit", "Audit to settle": "audit", Built: "audit", "Audited and fixed": "spec" }[w.step.state] : "";
  return h("div", { class: "pipe sheet", style: "overflow:hidden" }, w.nodes.map(n => {
    const cls = "pn" + (done[n.kind] ? " done" : "") + (now === n.kind ? " now" : "") + (!n.path && n.kind !== "spec" ? " none" : "");
    const inner = [h("b", {}, NODE[n.kind]), h("small", {}, n.kind === "spec" ? (w.spec ? "updated " + w.spec : "not yet") : n.path ? (n.kind === "brief" && w.approved ? "approved " + w.approved : n.kind === "build" ? w.built + " of " + w.n_parts + " parts" : n.kind === "audit" ? plural(w.audits.length, "audit") : n.title) : "not written")];
    return n.path ? h("a", { class: cls, href: "#/doc/" + n.path }, inner) : h("div", { class: cls }, inner);
  }));
}
function stepBox(w) {
  if (!w.step) return h("div", { class: "sheet pad act" }, h("b", {}, "Finished. "), w.spec ? "The spec was updated " + w.spec + "." : "");
  const s = w.step, c = s.need === "you" ? "you" : s.actions.some(a => a.kind === "launch" && a.action === "audit" && a.primary) ? "checker" : "claude";
  return h("div", { class: "sheet act " + c, style: "padding:16px 18px 16px 24px" }, h("h3", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" }, s.state, h("span", { class: "chip " + c }, s.need === "you" ? "waits for you" : "start a session")),
    h("p", { style: "margin:6px 0 12px" }, s.say), h("div", { class: "actions" }, s.actions.map(action)));
}
function workIndex() {
  const live = S.works.filter(w => !w.finished), fin = S.works.filter(w => w.finished);
  const one = w => h("section", { class: "sec" }, h("h2", {}, h("a", { href: "#/work/" + w.name, style: "color:inherit;text-decoration:none" }, w.title), h("small", {}, w.name)), pipeline(w), h("div", { style: "margin-top:12px" }, stepBox(w)),
    h("p", { style: "margin-top:10px" }, h("a", { href: "#/work/" + w.name }, "Parts, audits and questions")));
  return [head("Work", "A piece of work goes from design to brief to build to audit to spec. One file name runs through all of them."),
    S.sessions.length ? h("div", { class: "sec todo" }, S.sessions.map(sessionBox)) : "",
    live.length ? live.map(one) : h("div", { class: "sheet empty", style: "margin-top:24px" }, S.works.length ? "Everything is finished." : "No design yet. When decisions are made, Home offers to write the design."),
    fin.length ? h("section", { class: "sec" }, h("h2", {}, "Finished"), h("div", { class: "sheet" }, fin.map(w => h("div", { class: "crow", style: "grid-template-columns:1fr auto" }, h("a", { class: "ttl", href: "#/work/" + w.name, style: "text-decoration:none;color:inherit" }, w.title), h("span", { class: "muted" }, "spec " + w.spec))))) : "",
    legend()];
}
function workPage(name) {
  const w = S.works.find(x => x.name === name);
  if (!w) return h("div", { class: "sheet empty" }, "No such piece of work. ", h("a", { href: "#/work" }, "All work"));
  const ss = S.sessions.filter(s => s.work === w.name);
  return [crumbs(h("a", { href: "#/work" }, "Work"), w.name), head(w.title), h("div", { style: "margin-top:20px" }, pipeline(w)),
    h("section", { class: "sec" }, h("h2", {}, "Next"), ss.length ? h("div", { class: "todo", style: "margin-bottom:12px" }, ss.map(sessionBox)) : "", stepBox(w)),
    w.questions.length ? h("section", { class: "sec", id: "questions" }, h("h2", {}, "Open questions from the build", h("small", {}, "Answers are read by the next build session")), h("div", { class: "sheet" }, w.questions.map(q => questionBox(w, q)))) : "",
    w.parts.length ? h("section", { class: "sec" }, h("h2", {}, "Parts", h("small", {}, w.built + " of " + w.n_parts + " built")), h("div", { class: "sheet" }, w.parts.map(partRow))) : "",
    w.audits.length ? h("section", { class: "sec", id: "audit" }, h("h2", {}, "Audits", h("small", {}, "a fresh agent checks the build against the brief")), w.audits.map(a => auditBox(w, a))) : "",
    w.cards.length ? h("section", { class: "sec" }, h("h2", {}, "Cards behind it"), h("div", { class: "actions" }, w.cards.map(i => idChip(i)))) : ""];
}
function partRow(p) {
  const sub = [p.cards.length ? h("span", {}, "Cards ", p.cards.map(i => [idChip(i), " "])) : "", p.audit_after ? h("span", { class: "chip checker" }, p.audited ? "audited" : "audit planned") : "", p.model ? h("span", { class: "chip" }, p.model) : "",
    p.waits_on.length ? h("span", { class: "chip warn" }, "waits on " + p.waits_on.join(", ")) : ""];
  const list = p.items.length ? h("ul", { class: "items big" }, p.items.map(i => h("li", { class: i.done ? "done" : "" }, h("span", {}, richEl(i.text, "span")))))
    : p.planned.length ? h("ul", { class: "items big" }, p.planned.map(t => h("li", {}, h("span", {}, richEl(t, "span"))))) : "";
  return h("div", { class: "part " + p.state }, h("div", { class: "no" }, p.state === "done" ? "✓" : p.k), h("div", {}, h("h4", {}, richEl(p.title, "span")), h("div", { class: "meta" }, sub),
    p.delivers.length ? h("p", { class: "muted", style: "margin:6px 0 0;font-size:13px" }, "Delivers: " + p.delivers.join("; ")) : ""),
    h("div", { class: "stat" }, p.total ? p.done + " of " + p.total + " checks" : p.state === "now" ? "in progress" : p.state === "waits" ? "waiting for cards" : "not started"),
    list ? h("details", { class: "statements" }, h("summary", {}, p.items.length ? "The checks" : "What it must do"), list) : "");
}
const OUT = { waiting: "waiting", tofix: "to fix", fixed: "fixed", deferred: "deferred", skipped: "not fixing" };
function auditBox(w, a) {
  const pickable = a.picks === null && a.findings.length;
  const chosen = new Set(a.picks || []);
  const boxes = {};
  const send = async () => {
    const ids = Object.entries(boxes).filter(([, b]) => b.checked).map(([k]) => k), rest = Object.keys(boxes).filter(k => !ids.includes(k));
    const text = (ids.length === Object.keys(boxes).length ? "Picked: all" : "Picked: " + (ids.join(", ") || "none")) + (rest.length && ids.length ? "\nNot picked: " + rest.join(", ") : "");
    try { await api("/comment", { path: w.audit, text }); toast("Your picks are saved as a comment. Press Record my picks to have them written into the audit."); await refresh(); } catch (e) { toast(e.message, true); }
  };
  return h("div", { class: "sheet", style: "margin-bottom:14px" }, h("div", { class: "pad", style: "border-bottom:1px solid var(--rule-2)" }, h("div", { class: "actions" }, h("h3", {}, "After part " + a.k), h("span", { class: "muted" }, "covers " + a.covers + " · " + a.date),
    h("span", { class: "chip " + (a.tone === "ok" ? "ok" : a.tone === "bad" ? "bad" : "warn") }, a.phase)), a.verdict ? h("p", { class: "muted", style: "margin:8px 0 0;max-width:80ch" }, a.verdict.slice(0, 400) + (a.verdict.length > 400 ? "..." : "")) : "",
    h("div", { class: "actions", style: "margin-top:8px" }, Object.entries(a.counts).map(([k, n]) => h("span", { class: "sev " + k }, n + " " + k)))),
    a.findings.map(f => h("div", { class: "find" }, pickable ? h("label", { class: "sev " + f.sev, style: "cursor:pointer" }, (boxes[f.label] = h("input", { type: "checkbox", style: "margin-right:4px", checked: f.sev === "high" || f.sev === "medium" })), f.label) : h("span", { class: "sev " + f.sev }, f.label),
      h("div", {}, h("div", { class: "s" }, richEl(f.summary, "span")), f.change ? h("div", { class: "fx" }, "Fix: ", richEl(f.change, "span")) : ""),
      h("span", { class: "chip o-" + (f.o || "waiting") }, a.picks && chosen.has(f.label) && !f.o ? "picked" : OUT[f.o] || f.o || (a.picks ? "not picked" : "")),
      f.body ? h("details", {}, h("summary", {}, "Detail"), mdEl(f.body.trim(), w.audit)) : "")),
    pickable ? h("div", { class: "pad actions", style: "border-top:1px solid var(--rule-2)" }, h("button", { class: "btn you", onclick: send }, "Save my picks"), h("span", { class: "muted" }, "Then start the session that records them, and Fix."),
      h("a", { class: "btn", href: "#/doc/" + w.audit + "?at=comment" }, "Write a comment instead")) : "");
}
function questionBox(w, q) {
  const ta = h("textarea", { rows: 2, placeholder: "Your answer, or a question for Claude" });
  const post = kind => async () => { if (!ta.value.trim()) return; try { await api("/answer", { build: w.build, question: q.q, text: ta.value, kind }); ta.value = ""; toast(kind === "ask" ? "Question saved." : "Answer saved. The next build session reads it."); await refresh(); } catch (e) { toast(e.message, true); } };
  return h("div", { class: "qbox act " + (q.answer ? "claude" : "you") }, h("h4", {}, richEl(q.q, "span")), q.more.length ? h("div", { class: "muted" }, q.more.map(x => h("div", {}, richEl(x, "span")))) : "",
    q.thread.length ? h("div", { class: "thread" }, q.thread.map(e => h("div", { class: "msg " + (e.kind === "reply" ? "claude" : "you") }, h("small", {}, e.kind + " · " + e.time), e.text))) : "",
    h("div", { style: "margin-top:10px" }, ta, h("div", { class: "actions", style: "margin-top:8px" }, h("button", { class: "btn small primary", onclick: post("answer") }, "Answer"), h("button", { class: "btn small", onclick: post("ask") }, "Ask Claude"),
      q.asked ? action({ kind: "launch", action: "revise-questions", arg: w.brief, label: "Have Claude reply" }) : "")));
}

// ---- documents
function docRow(x, n) {
  return h("li", { class: n ? "" : "nonum" }, n ? h("span", { class: "n" }, n) : "", h("a", { class: "t", href: "#/doc/" + x.path }, x.title), h("span", { class: "meta" }, x.ago),
    x.summary ? h("div", { class: "sub" }, richEl(x.summary, "span")) : ["project", "page", "doc", "map", "workbench", "charter", "review"].includes(x.kind) ? h("div", { class: "sub mono" }, x.path) : "",
    x.cards && x.cards.length || x.work ? h("div", { class: "ids" }, x.cards.length ? [h("span", {}, "Explains"), x.cards.slice(0, 16).map(i => S.byId[i] ? idChip(i) : ""), x.cards.length > 16 ? "+" + (x.cards.length - 16) : ""] : "", x.work ? h("a", { href: "#/work/" + x.work }, "piece of work") : "") : "");
}
function docsPage() {
  const D = S.docs, f = h("input", { type: "text", placeholder: "Filter by title or card id", "aria-label": "Filter documents" });
  const box = h("div");
  const sec = (t, note, items, num) => items.length ? h("section", { class: "sec docsec" }, h("h2", {}, t, h("small", {}, items.length)), note ? h("p", { class: "sec-note" }, note) : "", h("div", { class: "sheet" }, h("ul", { class: "dl" }, items.map((x, i) => docRow(x, num ? i + 1 : 0))))) : "";
  const byWork = S.works.map(w => ({ w, files: w.nodes.filter(n => n.path) }));
  const draw = () => {
    const q = f.value.trim().toLowerCase();
    const keep = x => !q || x.title.toLowerCase().includes(q) || x.path.toLowerCase().includes(q) || (x.cards || []).some(c => c.toLowerCase() === q);
    const F = a => a.filter(keep);
    const proj = F([...D.project, ...D.workbench, ...D.map, ...D.projectdocs, ...D.pages.filter(p => !D.explainers.some(e => e.path === p.path))]);
    const parts = [sec("Explainers", "Written by Claude for each question, in the order you meet the cards.", F(D.explainers), true),
      !q && byWork.length ? h("section", { class: "sec docsec" }, h("h2", {}, "The work", h("small", {}, "design, brief, build, audit")), h("div", { class: "sheet" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, "Piece of work"), ["Design", "Brief", "Build note", "Audit"].map(k => h("th", {}, k)))),
        h("tbody", {}, byWork.map(({ w }) => h("tr", {}, h("td", {}, h("a", { href: "#/work/" + w.name }, w.title)), w.nodes.slice(0, 4).map(n => h("td", {}, n.path ? h("a", { href: "#/doc/" + n.path }, "Read") : h("span", { class: "muted" }, "not yet"))))))))) : "",
      q ? sec("Designs, briefs, builds and audits", "", F([...D.designs, ...D.briefs, ...D.builds, ...D.audits])) : "",
      sec("Reviews", "", F(D.reviews)), sec("The project's own pages", D.map_age ? "The map was built " + D.map_age.ago + (D.map_age.changed ? "; " + plural(D.map_age.changed, "file") + " changed since." : ".") : "", proj)];
    box.replaceChildren(...parts, parts.some(p => p) ? "" : h("div", { class: "sheet empty", style: "margin-top:20px" }, "Nothing matches."));
  };
  f.addEventListener("input", draw); draw();
  return [head("Documents", "Everything Claude wrote and everything the project publishes, each tied to the cards or the piece of work it belongs to."), h("div", { class: "filter" }, f), box];
}

refresh().catch(e => { view().replaceChildren(h("div", { class: "sheet pad" }, h("b", {}, "The board could not load: "), e.message)); });
