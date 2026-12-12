// Live wall: polls recent verdicts and the pipeline every 2 s.
UI.chrome();
const { el } = UI;

fetch("/qr.svg").then((r) => r.text()).then((svg) => { document.getElementById("qr").innerHTML = svg; });
document.getElementById("addr").textContent = location.host;
const clock = () => { document.getElementById("clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
clock(); setInterval(clock, 10000);

const seen = new Set();
let first = true;

function countTo(id, value) {
  const node = document.getElementById(id);
  const from = Number(node.textContent) || 0;
  if (from === value) return;
  const t0 = performance.now(), dur = 700;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur);
    node.textContent = Math.round(from + (value - from) * (1 - Math.pow(1 - p, 3)));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// Glowing points travel along the line under the pipeline while work is in flight.
const path = document.getElementById("flow-path");
function sendPackets(n) {
  const svg = document.getElementById("flow");
  const len = path.getTotalLength();
  for (let i = 0; i < Math.min(n, 5); i++) {
    const dot = document.createElementNS(svg.namespaceURI, "circle");
    dot.setAttribute("r", "3.5");
    svg.append(dot);
    const t0 = performance.now() + i * 350, dur = 2400;
    const move = (t) => {
      const p = (t - t0) / dur;
      if (p < 0) return requestAnimationFrame(move);
      if (p >= 1) return dot.remove();
      const pt = path.getPointAtLength(p * len);
      dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);
      requestAnimationFrame(move);
    };
    requestAnimationFrame(move);
  }
}

function pipeline(stats) {
  const d = stats.detonate, v = stats.verdict;
  const judging = v.waiting + v.in_progress;
  countTo("waiting", d.waiting);
  countTo("inflight", d.in_progress);
  countTo("judging", judging);
  document.getElementById("t-queue").classList.toggle("busy", d.waiting > 0);
  document.getElementById("t-browsers").classList.toggle("busy", d.in_progress > 0);
  document.getElementById("t-verdict").classList.toggle("busy", judging > 0);
  const active = d.waiting + d.in_progress + judging;
  if (active > 0) sendPackets(Math.max(1, Math.ceil(active / 3)));

  // One window per sandbox task (from ECS in the cloud): solid = running, dashed = starting.
  const box = document.getElementById("browsers");
  const b = stats.browsers;
  const running = b ? b.running : 1, desired = b ? Math.max(b.desired, b.running) : 1;
  const key = `${running}/${desired}`;
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren(...Array.from({ length: desired }, (_, i) => el("i", i < running ? "" : "starting")));
    box.title = `${running} sealed browser${running === 1 ? "" : "s"} running${desired > running ? `, ${desired - running} starting` : ""}`;
  }
}

function mini(c, isNew) {
  const v = c.verdict || {};
  const level = UI.levelOf(v);
  const card = el("article", `mini glass${isNew ? " new" : ""}`);
  const row = el("div", "top-row");
  row.append(el("span", "url", c.url ? UI.short(c.url) : "message without a link"), UI.levelPill(level));
  card.append(row, el("h3", null, v.headline || ""), el("p", null, c.seconds_to_verdict ? `checked in ${c.seconds_to_verdict.toFixed(1)} s` : ""));
  return card;
}

async function refresh() {
  try {
    const [recent, stats] = await Promise.all([
      fetch("/api/recent?limit=12").then((r) => r.json()),
      fetch("/api/stats").then((r) => r.json()),
    ]);
    if (stats.detonate) pipeline(stats);
    const checks = recent.checks || [];
    const feed = document.getElementById("feed");
    const key = checks.map((c) => c.id).join();
    if (checks.length && key !== feed.dataset.key) {
      feed.dataset.key = key;
      feed.replaceChildren(...checks.map((c) => {
        const isNew = !first && !seen.has(c.id);
        seen.add(c.id);
        return mini(c, isNew);
      }));
    }
    first = false;
    const count = (lvl) => checks.filter((c) => (c.verdict || {}).level === lvl).length;
    countTo("k-total", checks.length);
    countTo("k-dangerous", count("dangerous"));
    countTo("k-suspicious", count("suspicious"));
    countTo("k-safe", count("likely_safe"));
  } catch (_) { /* keep the last view on a network blip */ }
  setTimeout(refresh, 2000);
}
refresh();
