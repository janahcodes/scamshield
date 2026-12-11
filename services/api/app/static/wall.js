// Presentation wall: polls the recent verdicts and the queue/browser counts every 2 s.
const { el, verdictBlock } = UI;
document.querySelectorAll("[data-shield]").forEach((n) => (n.innerHTML = UI.shield()));

fetch("/qr.svg").then((r) => r.text()).then((svg) => { document.getElementById("qr").innerHTML = svg; });
document.getElementById("addr").textContent = location.host;

const seen = new Set();
let first = true;

// Smoothly count a number up or down to its new value.
function countTo(id, value) {
  const node = document.getElementById(id);
  const from = Number(node.textContent) || 0;
  if (from === value) return;
  const t0 = performance.now(), dur = 600;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur);
    node.textContent = Math.round(from + (value - from) * (1 - Math.pow(1 - p, 3)));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function card(c, isNew) {
  const { box, level } = verdictBlock(c.verdict || {}, { compact: true });
  const art = el("article", `check ${level}${isNew ? " new" : ""}`);
  const head = el("div", "check-head");
  head.append(el("span", "url", c.url || "Message without a link"));
  if (c.seconds_to_verdict) head.append(el("span", "timer", `${c.seconds_to_verdict.toFixed(1)} s`));
  art.append(head, box);
  return art;
}

function pipeline(stats) {
  const d = stats.detonate, v = stats.verdict;
  countTo("waiting", d.waiting);
  countTo("inflight", d.in_progress);
  countTo("judging", v.waiting + v.in_progress);
  document.getElementById("n-queue").classList.toggle("hot", d.waiting > 0);
  document.getElementById("n-browsers").classList.toggle("hot", d.in_progress > 0);
  document.getElementById("n-verdict").classList.toggle("hot", v.waiting + v.in_progress > 0);
  document.getElementById("p1").classList.toggle("idle", d.waiting + d.in_progress === 0);
  document.getElementById("p2").classList.toggle("idle", v.waiting + v.in_progress === 0);

  // One square per sandbox task (from ECS in AWS): solid = running, dashed = starting.
  const box = document.getElementById("browsers");
  const b = stats.browsers;
  const running = b ? b.running : 1, desired = b ? Math.max(b.desired, b.running) : 1;
  if (box.childElementCount !== desired || box.dataset.running !== String(running)) {
    box.replaceChildren(...Array.from({ length: desired }, (_, i) => el("i", i < running ? "" : "starting")));
    box.dataset.running = running;
    box.title = `${running} sandbox browser${running === 1 ? "" : "s"} running${desired > running ? `, ${desired - running} starting` : ""}`;
  }
}

async function refresh() {
  try {
    const [recent, stats] = await Promise.all([
      fetch("/api/recent?limit=24").then((r) => r.json()),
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
        return card(c, isNew);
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
