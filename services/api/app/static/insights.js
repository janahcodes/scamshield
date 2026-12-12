// Trends page: renders /api/insights. Values are labelled directly, so
// nothing depends on telling colors apart.
UI.chrome();
const { el } = UI;
const ORDER = ["dangerous", "suspicious", "likely_safe", "unknown"];

function figures(data) {
  const box = document.getElementById("levels");
  const total = el("div", "figure");
  total.append(el("b", null, String(data.total)), el("span", null, "links checked"));
  box.replaceChildren(total, ...ORDER.map((k) => {
    const f = el("div", `figure ${k}`);
    const n = data.levels[k] || 0;
    const pct = data.total ? Math.round((n / data.total) * 100) : 0;
    const label = el("span");
    label.append(el("i", "tag"), `${UI.LEVELS[k].label} · ${pct}%`);
    f.append(el("b", null, String(n)), label);
    return f;
  }));
}

function bars(id, rows, empty) {
  const box = document.getElementById(id);
  if (!rows.length) { box.replaceChildren(el("p", "empty-note", empty)); return; }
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
  if (!rows.length) { box.replaceChildren(el("p", "empty-note", "No checks yet this week.")); table.replaceChildren(); return; }
  const tot = (r) => ORDER.reduce((s, k) => s + (r[k] || 0), 0);
  const max = Math.max(...rows.map(tot));
  box.replaceChildren(...rows.map((r) => {
    const risky = (r.dangerous || 0) + (r.suspicious || 0), all = tot(r);
    const label = new Date(r.day + "T12:00:00Z").toLocaleDateString([], { weekday: "short", day: "numeric" });
    const col = el("div", "col");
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
    figures(data);
    bars("brands", data.brands, "No brand impersonation found this week.");
    bars("domains", data.domains, "No dangerous websites found this week.");
    const tl = document.getElementById("tlds");
    tl.replaceChildren(...(data.tlds.length ? [el("span", "kicker", "common endings")] : []),
      ...data.tlds.map(([t, n]) => el("span", "pill", `${t} ×${n}`)));
    days(data.days);
    document.getElementById("updated").textContent = `updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    document.getElementById("foot").textContent = data.median_seconds ? `Typical check time: ${data.median_seconds} s` : "";
  } catch (_) { /* keep the last view */ }
}
load();
setInterval(load, 30000);
