// Scam trends bulletin: renders /api/insights. Values are labelled directly,
// so nothing depends on telling colors apart.
UI.mountLogo();
const { el } = UI;

const LEVEL_ORDER = [["dangerous", "Stamped dangerous"], ["suspicious", "Suspicious"], ["likely_safe", "Looks safe"], ["unknown", "Not verified"]];

function levels(data) {
  const box = document.getElementById("levels");
  const total = el("div", "level-tile total");
  total.append(el("b", null, String(data.total)), el("span", null, "links inspected"));
  box.replaceChildren(total, ...LEVEL_ORDER.map(([k, label]) => {
    const t = el("div", `level-tile ${k}`);
    const n = data.levels[k] || 0;
    const pct = data.total ? Math.round((n / data.total) * 100) : 0;
    t.append(UI.stampEl(k), el("b", null, String(n)), el("span", null, `${label} · ${pct}%`));
    return t;
  }));
}

function hbars(id, rows, empty) {
  const box = document.getElementById(id);
  if (!rows.length) { box.replaceChildren(el("p", "panel-empty", empty)); return; }
  const max = Math.max(...rows.map((r) => r[1]));
  box.replaceChildren(...rows.map(([name, n], i) => {
    const row = el("div", "hbar");
    row.title = `${name}: ${n} link${n === 1 ? "" : "s"}`;
    const bar = el("span", "bar");
    bar.style.setProperty("--w", `${(n / max) * 100}%`);
    bar.style.animationDelay = `${i * 70}ms`;
    row.append(el("span", "name", name), bar, el("span", "n", String(n)));
    return row;
  }));
}

function days(rows) {
  const box = document.getElementById("days");
  const table = document.getElementById("days-table");
  if (!rows.length) { box.replaceChildren(el("p", "panel-empty", "No inspections yet this week.")); table.replaceChildren(); return; }
  const tot = (r) => LEVEL_ORDER.reduce((s, [k]) => s + (r[k] || 0), 0);
  const max = Math.max(...rows.map(tot));
  box.replaceChildren(...rows.map((r) => {
    const risky = (r.dangerous || 0) + (r.suspicious || 0), all = tot(r);
    const col = el("div", "col");
    const label = new Date(r.day + "T12:00:00Z").toLocaleDateString([], { weekday: "short", day: "numeric" });
    col.title = `${label}: ${all} checked, ${risky} dangerous or suspicious`;
    const stack = el("div", "stack");
    stack.style.setProperty("--h", `${(all / max) * 100}%`);
    const o = el("i", "other"), d = el("i", "risky");
    o.style.flexGrow = all - risky; d.style.flexGrow = risky;
    stack.append(o, d);
    col.append(el("span", "n", `${risky}/${all}`), stack, el("span", "day", label));
    return col;
  }));
  const head = el("tr");
  ["Day", "Checked", "Dangerous", "Suspicious", "Looks safe", "Not verified"].forEach((h) => head.append(el("th", null, h)));
  table.replaceChildren(head, ...rows.map((r) => {
    const tr = el("tr");
    [r.day, tot(r), r.dangerous || 0, r.suspicious || 0, r.likely_safe || 0, r.unknown || 0].forEach((v) => tr.append(el("td", null, String(v))));
    return tr;
  }));
}

async function load() {
  try {
    const data = await fetch("/api/insights").then((r) => r.json());
    levels(data);
    hbars("brands", data.brands, "No brand impersonation found this week.");
    hbars("domains", data.domains, "No dangerous websites found this week.");
    const tl = document.getElementById("tlds");
    tl.replaceChildren(...(data.tlds.length ? [el("span", "kicker", "Common endings:")] : []),
      ...data.tlds.map(([t, n]) => el("span", "tld", `${t} ×${n}`)));
    days(data.days);
    document.getElementById("updated").textContent = `updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    document.getElementById("foot").textContent = data.median_seconds ? `Typical inspection time: ${data.median_seconds} s` : "";
  } catch (_) { /* keep the last view */ }
}
load();
setInterval(load, 30000);
