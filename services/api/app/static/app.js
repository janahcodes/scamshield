// Check page: submit a message, then follow each link live until it has a verdict.
const { el, facts, verdictBlock, host } = UI;

document.querySelectorAll("[data-shield]").forEach((n) => (n.innerHTML = UI.shield()));

const form = document.getElementById("form");
const textBox = document.getElementById("text");
const results = document.getElementById("results");
const button = document.getElementById("go");

// "Try an example" buttons, filled from the server (fictional demo pages).
fetch("/api/config").then((r) => r.json()).then(({ samples }) => {
  if (!samples || !samples.length) return;
  const box = document.getElementById("samples");
  box.append(el("span", null, "Try an example:"));
  for (const s of samples) {
    const b = el("button", "chip", s.label);
    b.type = "button";
    b.addEventListener("click", () => { textBox.value = s.text; textBox.focus(); });
    box.append(b);
  }
}).catch(() => {});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = textBox.value.trim();
  if (!text) return;
  button.disabled = true;
  results.replaceChildren();
  try {
    const r = await fetch("/api/checks", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
    data.checks.forEach((c) => watch(c.id, c.url));
    results.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    results.append(el("p", "error", err.message));
  } finally {
    button.disabled = false;
  }
});

const STEPS = [
  ["open", "Opening it in a sealed cloud browser"],
  ["judge", "Checking what the page can't fake"],
  ["done", "Your answer"],
];

function watch(id, url) {
  const card = el("article", "check pending");
  const head = el("div", "check-head");
  const timer = el("span", "timer", "0.0 s");
  head.append(el("span", "url", url || "Message without a link"), timer);

  const scan = el("div", "scan");
  const radar = el("div", "radar");
  for (let i = 0; i < 3; i++) {
    const b = el("i", "blip");
    b.style.left = `${25 + Math.random() * 60}%`;
    b.style.top = `${20 + Math.random() * 60}%`;
    b.style.animationDelay = `${Math.random() * 1.6}s`;
    radar.append(b);
  }
  const steps = el("ol", "steps");
  for (const [key, text] of STEPS) { const li = el("li", null, text); li.dataset.step = key; steps.append(li); }
  scan.append(radar, steps);
  card.append(head, scan);
  results.append(card);

  const setStep = (key) => {
    let reached = false;
    for (const li of steps.children) {
      if (li.dataset.step === key) { li.className = "active"; reached = true; }
      else li.className = reached ? "" : "done";
    }
  };
  setStep(url ? "open" : "judge");

  const started = performance.now();
  const clock = setInterval(() => { timer.textContent = `${((performance.now() - started) / 1000).toFixed(1)} s`; }, 100);

  const tick = async () => {
    try {
      const r = await fetch(`/api/checks/${id}`);
      const c = await r.json();
      if (c.stage === "judging") setStep("judge");
      if (c.status === "done") return finish(c);
      if (c.status === "timed_out") return finish({ ...c, verdict: timedOut() });
    } catch (_) { /* network blip: keep polling */ }
    if (performance.now() - started > 6 * 60 * 1000) return finish({ verdict: timedOut() });
    setTimeout(tick, 1200);
  };

  const finish = (c) => {
    clearInterval(clock);
    if (c.seconds_to_verdict) timer.textContent = `${c.seconds_to_verdict.toFixed(1)} s`;
    render(card, scan, c);
  };
  tick();
}

function timedOut() {
  return {
    level: "unknown",
    headline: "We couldn't finish checking this link",
    explanation: "Our safe browser didn't get an answer in time.",
    advice: "Treat it as suspicious: don't tap the link. Contact the company using a number or website you already know.",
  };
}

function render(card, scan, c) {
  const { box, level } = verdictBlock(c.verdict || {});
  card.className = `check ${level}`;

  const list = facts(c.evidence, c.seconds_to_verdict);
  const chain = (c.evidence && c.evidence.chain) || [];
  if (list.length || c.has_screenshot) {
    const ev = el("div", "evidence");
    const left = el("div");
    if (list.length) {
      left.append(el("h3", null, "What we found"));
      const ul = el("ul", "facts");
      list.forEach((f, i) => {
        const li = el("li", f.tone);
        li.style.setProperty("--i", i);
        li.append(el("span", "ico", f.icon), el("span", null, f.text));
        ul.append(li);
      });
      left.append(ul);
    }
    if (chain.length > 1) {
      left.append(el("h3", null, "Where the link took us"));
      const path = el("div", "path");
      chain.forEach((u, i) => {
        if (i) path.append(el("i", null, "→"));
        const s = el("span", null, host(u) + new URL(u, "http://x").pathname);
        s.title = u;
        path.append(s);
      });
      left.append(path);
    }
    ev.append(left);
    if (c.has_screenshot) {
      const fig = el("figure", "phone");
      fig.style.margin = "0";
      const img = el("img");
      img.alt = "Screenshot of the website, taken by our safe browser";
      img.loading = "lazy";
      img.src = `/api/checks/${c.id}/screenshot`;
      fig.append(img, el("figcaption", null, "What the page looks like on a phone"));
      ev.append(fig);
    }
    box.append(ev);
  }
  scan.replaceWith(box);
}
