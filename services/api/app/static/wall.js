// Live inspection desk: polls recent verdicts and the pipeline every 2 s.
UI.mountLogo();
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

// Sends a few envelopes down the belt; more traffic = more envelopes.
function sendEnvelopes(n) {
  const box = document.getElementById("envelopes");
  for (let i = 0; i < Math.min(n, 6); i++) {
    setTimeout(() => {
      const env = el("i");
      box.append(env);
      env.addEventListener("animationend", () => env.remove());
    }, i * 320);
  }
}

function line(stats) {
  const d = stats.detonate, v = stats.verdict;
  const judging = v.waiting + v.in_progress;
  countTo("waiting", d.waiting);
  countTo("inflight", d.in_progress);
  countTo("judging", judging);
  document.getElementById("t-queue").classList.toggle("busy", d.waiting > 0);
  document.getElementById("t-browsers").classList.toggle("busy", d.in_progress > 0);
  document.getElementById("t-verdict").classList.toggle("busy", judging > 0);
  const active = d.waiting + d.in_progress + judging;
  document.getElementById("belt").classList.toggle("still", active === 0);
  if (active > 0) sendEnvelopes(Math.max(1, Math.ceil(active / 3)));

  // One window per sandbox task (from ECS in the cloud): solid = running, striped = starting.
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

function card(c, isNew) {
  const shell = UI.caseShell(c.id, c.url, c.created_at);
  if (isNew) shell.c.classList.add("new");
  UI.renderVerdict(shell, c, { compact: true });
  if (!isNew) shell.c.classList.remove("impact");
  return shell.c;
}

async function refresh() {
  try {
    const [recent, stats] = await Promise.all([
      fetch("/api/recent?limit=24").then((r) => r.json()),
      fetch("/api/stats").then((r) => r.json()),
    ]);
    if (stats.detonate) line(stats);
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
