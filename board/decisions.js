const state = JSON.parse(localStorage.getItem(KEY) || "{}");   // {id: {choice, note}}
const save = () => localStorage.setItem(KEY, JSON.stringify(state));
const ids = Object.keys(META);
// a question rewritten since it was answered (rev in the YAML went up) is asked again; the old answer is kept as prev
const reask = {};
for (const id of ids) {
  const s = state[id];
  if (s && s.choice && (s.rev || 1) !== META[id].rev) { reask[id] = s.choice; s.prev = s.choice; delete s.choice; s.rev = META[id].rev; }
}
save();

function paint() {
  let n = 0;
  for (const id of ids) {
    const s = state[id] || {};
    const el = document.getElementById(id);
    const tag = document.querySelector('[data-state="' + id + '"]');
    if (s.choice) {
      n++;
      el.classList.add("chosen");
      tag.textContent = META[id].draft ? (s.choice === "keep" ? "Keep" : "Drop") : "Chosen: " + s.choice + (s.choice === META[id].rec ? " (recommended)" : "");
    } else {
      el.classList.remove("chosen");
      tag.textContent = reask[id] ? "Asked again: the question changed since you chose " + reask[id] : "Open";
      tag.classList.toggle("reask", !!reask[id]);
    }
  }
  document.getElementById("prog-text").textContent = n + " of " + ids.length + " marked";
  document.getElementById("prog-bar").style.width = (100 * n / ids.length) + "%";
  applyFilter();
}

for (const id of ids) {
  const s = state[id] || {};
  if (s.choice) {
    const r = document.querySelector('input[name="' + id + '"][value="' + s.choice + '"]');
    if (r) r.checked = true;
  }
  const t = document.querySelector('[data-note="' + id + '"]');
  if (t && s.note) t.value = s.note;
}
{ const t = document.querySelector('[data-note="_new"]'); if (t && state._new && state._new.note) t.value = state._new.note; }

document.addEventListener("change", e => {
  const t = e.target;
  if (t.type === "radio" && META[t.name]) {
    state[t.name] = Object.assign(state[t.name] || {}, {choice: t.value, rev: META[t.name].rev});
    delete reask[t.name];
    save(); paint();
  }
});
document.addEventListener("input", e => {
  const id = e.target.dataset && e.target.dataset.note;
  if (id) { state[id] = Object.assign(state[id] || {}, {note: e.target.value}); save(); }
});

document.querySelectorAll("[data-accept-group], [data-accept-sel]").forEach(b => b.addEventListener("click", () => {
  const sec = b.closest("section");
  sec.querySelectorAll(b.dataset.acceptSel || '.dec[data-stakes="default"]').forEach(el => {
    const id = el.dataset.id;
    if (!(state[id] && state[id].choice)) {
      state[id] = Object.assign(state[id] || {}, {choice: META[id].rec, rev: META[id].rev});
      const r = document.querySelector('input[name="' + id + '"][value="' + META[id].rec + '"]');
      if (r) r.checked = true;
    }
  });
  save(); paint();
}));

let filter = "all";
function applyFilter() {
  document.querySelectorAll(".dec").forEach(el => {
    const id = el.dataset.id;
    const hide = (filter === "judgment" && el.dataset.stakes === "default")
      || (filter === "open" && state[id] && state[id].choice);
    el.hidden = !!hide;
  });
  document.querySelectorAll(".dflt-block").forEach(b => { b.hidden = filter === "judgment"; });
}
document.querySelectorAll(".btn.f").forEach(b => b.addEventListener("click", () => {
  filter = b.dataset.filter;
  document.querySelectorAll(".btn.f").forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
  applyFilter();
}));

document.getElementById("export").addEventListener("click", async () => {
  const lines = [], open = [];
  for (const id of ids) {
    const s = state[id] || {}, m = META[id];
    if (!s.choice) { if (s.note && s.note.trim()) lines.push(id + " " + m.title + ": no choice\n    note: " + s.note.trim().replace(/\n/g, " ")); open.push(id); continue; }
    let l = id + " " + m.title + ": " + (m.draft ? (s.choice === "keep" ? "KEEP (proposed question)" : "DROP (proposed question)") : s.choice + " (" + m.labels[s.choice] + ")");
    if (!m.draft && s.choice !== m.rec) l += " [not the recommendation: " + m.rec + "]";
    if (s.note && s.note.trim()) l += "\n    note: " + s.note.trim().replace(/\n/g, " ");
    lines.push(l);
  }
  let txt = "Board: " + BOARD + "\n" + lines.join("\n");
  if (state._new && state._new.note && state._new.note.trim()) txt += "\nQuestions to add:\n" + state._new.note.trim().split("\n").map(x => "  - " + x).join("\n");
  if (open.length) txt += "\nNot marked: " + open.join(", ");
  const ta = document.getElementById("exp-txt");
  ta.value = txt;
  let msg = "Paste this into the terminal session.";
  let sent = false;
  if (location.protocol.startsWith("http")) {
    try { const r = await fetch("/inbox", {method: "POST", body: txt}); sent = r.ok; } catch (e) {}
  }
  if (sent) msg = "Sent. Press Record on the Overview tab, or run /workbench:record.";
  else { try { await navigator.clipboard.writeText(txt); msg = "Copied to the clipboard (open the board through workbench to send directly). Paste it into the terminal."; } catch (e) {} }
  document.getElementById("exp-msg").textContent = msg;
  document.getElementById("exp-dlg").showModal();
  ta.select();
});

document.getElementById("reset").addEventListener("click", () => {
  if (!confirm("Clear all choices and notes on this board?")) return;
  for (const k of Object.keys(state)) delete state[k];
  save();
  document.querySelectorAll('.dec input[type="radio"]').forEach(r => { r.checked = false; });
  document.querySelectorAll("[data-note]").forEach(t => { t.value = ""; });
  paint();
});

paint();
