// Turning text into something to read: markdown with maths and diagrams, a small HTML allowlist for card text,
// and the document view itself (markdown in a page, HTML in a frame).
import { h, api, go, toast } from "./app.js";

const CDN = "https://cdn.jsdelivr.net/npm/";
const lib = {};
const load = (k, url) => (lib[k] ||= import(url).catch(e => { delete lib[k]; throw e; }));
const marked = () => load("marked", CDN + "marked@14/lib/marked.esm.js");
const katex = () => load("katex", CDN + "katex@0.16.11/dist/katex.mjs").then(m => m.default || m);
const mermaid = () => load("mermaid", CDN + "mermaid@11/dist/mermaid.esm.min.mjs").then(m => m.default);

export const slug = s => s.toLowerCase().replace(/<[^>]+>/g, "").replace(/[^\w\s-]/g, "").trim().replace(/\s+/g, "-");
const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// ---- maths: pulled out before markdown sees it, put back as KaTeX
const hold = (keep, kind, body) => { keep.push([kind, body]); return "\x01" + (keep.length - 1) + "\x02"; };
function protect(text, skipCode) {
  const keep = [];
  let t = text;
  if (!skipCode) {
    t = t.replace(/(^|\n)([ \t]*)(\`\`\`|~~~)[^\n]*\n[\s\S]*?\n[ \t]*\3/g, m => hold(keep, "raw", m));
    t = t.replace(/\`[^\`\n]+\`/g, m => hold(keep, "raw", m));
  }
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, (m, b) => hold(keep, "d", b))
       .replace(/\\\[([\s\S]+?)\\\]/g, (m, b) => hold(keep, "d", b))
       .replace(/\\\(([\s\S]+?)\\\)/g, (m, b) => hold(keep, "i", b))
       .replace(/(^|[^\\$\w])\$(?!\s)([^$\n]+?)(?<!\s)\$(?![\w$])/g, (m, pre, b) => pre + hold(keep, "i", b));
  return [t, keep];
}
async function restore(html, keep) {
  let K = null;
  if (keep.some(k => k[0] !== "raw")) { try { K = await katex(); } catch { /* offline: show the source */ } }
  return html.replace(/\x01(\d+)\x02/g, (m, i) => {
    const [kind, body] = keep[+i];
    if (kind === "raw") return esc(body);
    if (!K) return esc((kind === "d" ? "$$" : "$") + body + (kind === "d" ? "$$" : "$"));
    try { return K.renderToString(body, { displayMode: kind === "d", throwOnError: false }); } catch { return esc(body); }
  });
}

export async function mdHtml(text) {
  const [t, keep] = protect(text);
  const M = await marked();
  const back = t.replace(/\x01(\d+)\x02/g, (m, i) => keep[+i][0] === "raw" ? keep[+i][1] : m);   // code goes back before marked so fences still parse
  const html = M.marked.parse(back, { gfm: true });
  return restore(html, keep.map(k => k[0] === "raw" ? ["raw", ""] : k));
}

// ---- a small allowlist for the HTML a card carries
const OK = new Set("A B I EM STRONG CODE P UL OL LI BR SUB SUP SPAN SMALL PRE BLOCKQUOTE KBD DIV H4 H5 TABLE THEAD TBODY TR TH TD".split(" "));
const GONE = new Set("SCRIPT STYLE IFRAME OBJECT EMBED LINK META FORM INPUT BUTTON".split(" "));
export function clean(html) {
  const doc = new DOMParser().parseFromString("<body>" + html + "</body>", "text/html");
  const walk = n => {
    for (const c of [...n.childNodes]) {
      if (c.nodeType === 3) continue;
      if (c.nodeType !== 1 || GONE.has(c.tagName)) { c.remove(); continue; }
      walk(c);
      if (!OK.has(c.tagName)) { c.replaceWith(...c.childNodes); continue; }
      for (const a of [...c.attributes]) if (!(c.tagName === "A" && a.name === "href")) c.removeAttribute(a.name);
      if (c.tagName === "A") {
        const u = c.getAttribute("href") || "";
        if (/^\s*(javascript|data):/i.test(u)) c.removeAttribute("href");
        else fixLink(c, "");
      }
    }
  };
  walk(doc.body);
  return doc.body.innerHTML;
}
export async function rich(html) {
  const [t, keep] = protect(clean(html), true);
  return restore(t, keep);
}
export const richEl = (html, tag = "div") => { const e = h(tag, { class: "rich" }); rich(html || "").then(x => { e.innerHTML = x; }); return e; };
export const mdEl = (text, from = "") => {
  const e = h("div", { class: "md" });
  mdHtml(text || "").then(html => {
    e.innerHTML = html;
    e.querySelectorAll("a[href]").forEach(a => fixLink(a, from));
    e.querySelectorAll("img[src]").forEach(i => { const s = i.getAttribute("src"); if (!/^(https?:|data:|\/)/.test(s)) i.src = "/raw/" + norm(dirOf(from) + s); });
    e.querySelectorAll("table").forEach(t => { const w = h("div", { class: "table-wrap" }); t.replaceWith(w); w.append(t); });
    drawMermaid(e);
  }).catch(() => {
    e.className = "pre";
    e.textContent = text || "";
  });
  return e;
};

// ---- links inside documents go to the reader
function norm(p) { const o = []; for (const s of p.split("/")) { if (s === "..") o.pop(); else if (s && s !== ".") o.push(s); } return o.join("/"); }
const dirOf = p => (p ? p.replace(/[^/]*$/, "") : "");
function fixLink(a, from) {
  const u = a.getAttribute("href");
  if (u == null) return;
  if (/^[a-z][a-z0-9+.-]*:/i.test(u) || u.startsWith("//")) { a.target = "_blank"; a.rel = "noopener"; return; }
  const [p, frag] = u.split("#");
  if (!p) { a.dataset.frag = frag || ""; a.setAttribute("href", "#"); return; }
  const abs = p.startsWith("/doc/") ? p.slice(5) : p.startsWith("/") ? p.slice(1) : norm(dirOf(from) + p);
  if (!/\.(md|html)$/i.test(p)) { a.setAttribute("href", "/" + abs); a.target = "_blank"; return; }
  a.setAttribute("href", "#/doc/" + abs + (frag ? "?at=" + encodeURIComponent(frag) : ""));
}

// ---- the document view
export async function docView(path, at, host, opts = {}) {
  let d;
  try { d = await api("/api/doc?path=" + encodeURIComponent(path)); }
  catch {
    const r = await api("/api/link?u=" + encodeURIComponent(path)).catch(() => ({}));
    if (r.path && r.path !== path) { go("/doc/" + r.path + (r.frag ? "?at=" + encodeURIComponent(r.frag) : ""), true); return null; }
    host.replaceChildren(h("div", { class: "sheet empty" }, "That file is not in the project: ", h("code", {}, path)));
    return null;
  }
  const body = h("div");
  const paper = h("div", { class: "paper" + (d.type === "html" ? " embed" : "") }, body);
  const toc = [];
  let m = null;
  if (d.type === "md") {
    m = h("div", { class: "md" });
    m.innerHTML = await mdHtml(d.text);
    m.querySelectorAll("a[href]").forEach(a => fixLink(a, d.path));
    const used = new Set();
    m.querySelectorAll("h1,h2,h3,h4").forEach(e => {
      const s = slug(e.textContent) || "section"; let n = s, i = 1;
      while (used.has(n)) n = s + "-" + i++;
      used.add(n); e.id = n;
      if (e.tagName === "H2" || e.tagName === "H3") toc.push([e.tagName === "H2" ? 2 : 3, e.textContent, n]);
    });
    m.querySelectorAll("img[src]").forEach(i => { const s = i.getAttribute("src"); if (!/^(https?:|data:|\/)/.test(s)) i.src = "/raw/" + norm(dirOf(d.path) + s); });
    m.querySelectorAll("table").forEach(t => { const w = h("div", { class: "table-wrap" }); t.replaceWith(w); w.append(t); });
    m.addEventListener("click", e => { const a = e.target.closest("a[data-frag]"); if (a) { e.preventDefault(); jump(a.dataset.frag); } });
    body.append(m);
  } else {
    const f = h("iframe", { class: "embed", src: d.src + (at ? "#" + at : ""), title: d.title, sandbox: "allow-same-origin allow-scripts allow-popups" });
    f.addEventListener("load", () => wireFrame(f));
    body.append(f);
  }
  const wide = d.type === "html";
  host.replaceChildren(h("div", { class: "reader" + (wide ? " wide" : "") }, h("div", {}, docBar(d), paper, opts.comment === false ? "" : commentBox(d)), railOf(d, toc)));
  if (m) {
    drawMermaid(m);
    if (at === "comment") document.getElementById("cbox")?.scrollIntoView({ block: "center" });
    else if (at) setTimeout(() => jump(at), 80);
    watchToc(host);
  }
  return d;
}
function jump(id) { document.getElementById(id)?.scrollIntoView({ block: "start" }); }
async function drawMermaid(root) {
  const blocks = [...root.querySelectorAll("pre > code.language-mermaid")];
  if (!blocks.length) return;
  try {
    const M = await mermaid();
    const dark = document.documentElement.dataset.theme === "dark";
    const noMax = { useMaxWidth: false };
    M.initialize({
      startOnLoad: false,
      theme: dark ? "dark" : "neutral",
      securityLevel: "strict",
      fontFamily: "IBM Plex Sans, sans-serif",
      themeVariables: { fontSize: "15px" },
      flowchart: noMax, sequence: noMax, state: noMax, class: noMax, er: noMax
    });
    for (const [i, c] of blocks.entries()) {
      const pre = c.parentElement;
      try {
        const { svg } = await M.render("mm" + Date.now() + i, c.textContent);
        const scroll = h("div", { class: "mermaid-scroll" });
        scroll.innerHTML = svg;
        const btn = h("button", { type: "button", class: "btn small mm-expand", title: "Expand diagram", onclick: () => openDiagram(scroll.innerHTML) }, "Expand");
        const box = h("div", { class: "mermaid-out" }, btn, scroll);
        scroll.addEventListener("dblclick", () => openDiagram(scroll.innerHTML));
        pre.replaceWith(box);
      }
      catch { pre.classList.add("mermaid-bad"); }
    }
  } catch { /* offline: the source stays as a code block */ }
}
function openDiagram(svgHtml) {
  const stage = h("div", { class: "mm-stage" });
  stage.innerHTML = svgHtml;
  const svg = stage.querySelector("svg");
  if (!svg) return;
  const vb = svg.viewBox?.baseVal;
  const natW = (vb && vb.width) || parseFloat(svg.getAttribute("width")) || svg.getBoundingClientRect().width || 800;
  const natH = (vb && vb.height) || parseFloat(svg.getAttribute("height")) || svg.getBoundingClientRect().height || 400;
  let zoom = 1;
  const pct = h("span", { class: "mono muted mm-pct" });
  const apply = z => {
    zoom = Math.min(3, Math.max(0.25, z));
    svg.style.width = Math.round(natW * zoom) + "px";
    svg.style.height = Math.round(natH * zoom) + "px";
    pct.textContent = Math.round(zoom * 100) + "%";
  };
  const fit = () => {
    const r = stage.getBoundingClientRect();
    if (!r.width || !r.height) return;
    apply(Math.min(1.5, (r.width - 48) / natW, (r.height - 48) / natH));
  };
  const dlg = h("dialog", { class: "mm-dlg" },
    h("div", { class: "mm-bar" },
      h("div", { class: "actions" },
        h("button", { type: "button", class: "btn small", onclick: () => apply(zoom - 0.2) }, "−"),
        pct,
        h("button", { type: "button", class: "btn small", onclick: () => apply(zoom + 0.2) }, "+"),
        h("button", { type: "button", class: "btn small", onclick: fit }, "Fit"),
        h("button", { type: "button", class: "btn small", onclick: () => apply(1) }, "100%")),
      h("button", { type: "button", class: "btn small", onclick: () => dlg.close() }, "Close")),
    stage);
  dlg.addEventListener("close", () => dlg.remove());
  dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
  document.body.append(dlg);
  dlg.showModal();
  requestAnimationFrame(fit);
}
function wireFrame(f) {
  try {
    const win = f.contentWindow, doc = f.contentDocument;
    const fit = () => { f.style.height = Math.max(520, doc.documentElement.scrollHeight + 4) + "px"; };
    fit(); new ResizeObserver(fit).observe(doc.documentElement);
    doc.addEventListener("click", async e => {
      const a = e.target.closest("a[href]"); if (!a) return;
      const u = new URL(a.getAttribute("href"), win.location.href);
      if (u.origin !== location.origin) { a.target = "_blank"; return; }
      if (u.pathname === win.location.pathname && u.hash) return;     // an anchor inside the page
      e.preventDefault();
      const r = await api("/api/link?u=" + encodeURIComponent(u.pathname.replace(/^\/(doc|raw)\//, "") + u.hash)).catch(() => ({}));
      if (r.path) go("/doc/" + r.path + (r.frag ? "?at=" + encodeURIComponent(r.frag) : ""));
      else window.open(u.href, "_blank");
    });
  } catch { /* a page from elsewhere: leave it alone */ }
}
function watchToc(host) {
  const links = [...host.querySelectorAll(".toc a")]; if (!links.length) return;
  const io = new IntersectionObserver(es => { for (const e of es) if (e.isIntersecting) links.forEach(l => l.classList.toggle("on", l.dataset.id === e.target.id)); }, { rootMargin: "-80px 0px -70% 0px" });
  links.forEach(a => { const x = document.getElementById(a.dataset.id); if (x) io.observe(x); });
}
export const KIND = { design: "Design", brief: "Brief", build: "Build note", audit: "Audit", note: "Explainer", page: "Page", review: "Review", charter: "Charter", project: "Project", map: "Map", workbench: "Workbench", doc: "Document", spec: "Spec" };
function docBar(d) {
  return h("div", { class: "docbar" }, h("span", {}, h("span", { class: "kind" }, KIND[d.belongs.kind] || "Document"), " · ", h("code", {}, d.path), " · changed ", d.ago),
    d.type === "html" ? h("a", { href: d.src, target: "_blank", rel: "noopener" }, "Open on its own") : "");
}
function railOf(d, toc) {
  const b = d.belongs, r = h("aside", { class: "rail" });
  if (b.work) r.append(h("div", {}, h("h4", {}, "Belongs to"), h("a", { class: "here", href: "#/work/" + b.work.name }, b.work.title),
    h("ul", { class: "files" }, b.files.map(f => h("li", {}, h("a", { class: f.here ? "here" : "", href: "#/doc/" + f.path }, h("span", { class: "kind" }, KIND[f.kind]), h("span", {}, f.here ? "this page" : f.title)))))));
  if (b.cards.length) r.append(h("div", {}, h("h4", {}, b.kind === "note" || b.kind === "page" ? "Explains" : "Cards"),
    h("div", { class: "actions" }, b.cards.map(c => h("a", { class: "id", href: "#/cards/" + c }, c)))));
  if (toc.length) r.append(h("div", { class: "toc" }, h("h4", {}, "On this page"), h("ol", {}, toc.map(([lv, t, id]) =>
    h("li", {}, h("a", { class: "h" + lv, "data-id": id, href: "#/doc/" + d.path + "?at=" + id, onclick: e => { e.preventDefault(); jump(id); } }, t))))));
  return r;
}
function commentBox(d) {
  const c = d.comments; if (!c) return "";
  const ta = h("textarea", { rows: 4, placeholder: c.kind === "audit" ? "Which findings to fix (Picked: H1, M2), or a question about the audit" : "What to change, or a question about the brief" });
  const send = h("button", { class: "btn primary", onclick: async () => {
    if (!ta.value.trim()) return;
    try { await api("/comment", { path: d.path, text: ta.value }); ta.value = ""; toast("Comment saved. Start the answer session from Home or the piece of work."); } catch (e) { toast(e.message, true); }
  } }, "Save comment");
  return h("section", { class: "cbox sheet pad", id: "cbox" },
    h("h3", {}, c.kind === "audit" ? "Comment on this audit" : "Comment on this brief"),
    h("p", { class: "muted" }, "A comment waits in the thread until you start the session that answers it. ", c.state === "open" ? h("b", {}, "Some comments are waiting for an answer.") : ""),
    ta, h("div", { class: "actions", style: "margin-top:10px" }, send, c.thread ? h("a", { href: "#/doc/" + c.thread }, "Read the thread") : ""));
}
