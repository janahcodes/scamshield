// ScamShield page: submit a message, then poll each check until it has a verdict.
const LABELS = {
  dangerous: "Dangerous",
  suspicious: "Suspicious",
  likely_safe: "Looks safe",
  unknown: "Couldn't check",
};

const form = document.getElementById("form");
const results = document.getElementById("results");
const button = document.getElementById("go");

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  button.disabled = true;
  results.innerHTML = "";
  try {
    const r = await fetch("/api/checks", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Something went wrong.");
    for (const c of data.checks) watch(c.id, c.url);
  } catch (err) {
    results.innerHTML = `<p class="error">${escapeHtml(err.message)}</p>`;
  } finally {
    button.disabled = false;
  }
});

function watch(id, url) {
  const card = document.getElementById("card").content.firstElementChild.cloneNode(true);
  card.querySelector(".url").textContent = url ? `Link: ${url}` : "Message without a link";
  results.appendChild(card);
  const started = Date.now();
  const tick = async () => {
    try {
      const r = await fetch(`/api/checks/${id}`);
      const c = await r.json();
      if (c.status === "done") return render(card, c);
      if (c.status === "timed_out") return render(card, { ...c, verdict: timedOut() });
    } catch (_) { /* network blip: keep polling */ }
    if (Date.now() - started > 6 * 60 * 1000) return render(card, { verdict: timedOut() });
    setTimeout(tick, 1500);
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

function render(card, c) {
  const v = c.verdict || {};
  card.className = `card ${v.level || "unknown"}`;
  card.querySelector(".level").textContent = LABELS[v.level] || "Result";
  card.querySelector(".headline").textContent = v.headline || "";
  card.querySelector(".explanation").textContent = v.explanation || "";
  card.querySelector(".advice").textContent = v.advice || "";

  const ev = c.evidence;
  if (!ev) return;
  const facts = [];
  if (ev.final_domain) facts.push(`The link ends up on: ${ev.final_domain}`);
  if (ev.redirects > 0) facts.push(`It bounced through ${ev.redirects} other address${ev.redirects > 1 ? "es" : ""} first`);
  if (ev.domain_age_days != null) facts.push(`That website was registered ${ageText(ev.domain_age_days)}`);
  if (ev.brand) facts.push(`The page claims to be ${ev.brand}`);
  if (ev.asks_card) facts.push("It asks for a card number");
  if (ev.asks_password) facts.push("It asks for a password");
  if (ev.feed_match) facts.push("It's on a public list of known scam sites");
  if (ev.https === false) facts.push("The connection isn't encrypted (no https)");
  if (ev.load_error) facts.push(`Our browser couldn't open it: ${ev.load_error}`);
  if (c.seconds_to_verdict) facts.push(`Checked in ${c.seconds_to_verdict.toFixed(1)} seconds`);
  const list = card.querySelector(".facts");
  for (const f of facts) {
    const li = document.createElement("li");
    li.textContent = f;
    list.appendChild(li);
  }
  if (c.has_screenshot) {
    const img = card.querySelector(".shot");
    img.src = `/api/checks/${c.id}/screenshot`;
    img.hidden = false;
  }
  card.querySelector(".evidence").hidden = facts.length === 0 && !c.has_screenshot;
}

function ageText(days) {
  if (days < 1) return "today";
  if (days < 60) return `${days} day${days === 1 ? "" : "s"} ago`;
  if (days < 730) return `${Math.round(days / 30)} months ago`;
  return `${Math.round(days / 365)} years ago`;
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}
