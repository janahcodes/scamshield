// Shared rendering for the check page, the case page and the wall.
// Server text is always inserted with textContent, never as HTML.
const UI = (() => {
  const LEVELS = {
    dangerous: { stamp: "Dangerous" },
    suspicious: { stamp: "Suspicious" },
    likely_safe: { stamp: "Looks safe" },
    unknown: { stamp: "Not verified" },
  };

  const LOGO = '<svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="21" fill="none" stroke="#1d1a15" stroke-width="3"/><circle cx="24" cy="24" r="16" fill="none" stroke="#1d1a15" stroke-width="1.5" stroke-dasharray="2 3"/><path d="M24 12l9 3.4v6.3c0 6-3.8 10.6-9 12.8-5.2-2.2-9-6.8-9-12.8v-6.3z" fill="#c4361b"/><path d="M19.5 23.5l3.2 3.2 6-6.4" fill="none" stroke="#fffaf0" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  const caseNo = (id) => `${id.slice(0, 4)}-${id.slice(4, 8)}`.toUpperCase();
  const when = (ts) => new Date((ts || Date.now() / 1000) * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const hostPath = (u) => { try { const x = new URL(u); return x.host + (x.pathname === "/" ? "" : x.pathname); } catch (_) { return u; } };

  function ageText(days) {
    if (days < 1) return "today";
    if (days < 60) return `${days} day${days === 1 ? "" : "s"} ago`;
    if (days < 730) return `${Math.round(days / 30)} months ago`;
    return `${Math.round(days / 365)} years ago`;
  }

  // Evidence as exhibits: {tone: bad|warn|good|info, label, text}
  function exhibits(ev) {
    const out = [];
    if (!ev) return out;
    const add = (tone, label, text) => out.push({ tone, label, text });
    if (ev.feed_match) add("bad", "Known scam", "This website is on a public list of known scam sites.");
    if (ev.brand) add("bad", "Impersonation", `The page uses the name ${ev.brand}, but this isn't ${ev.brand}'s real website.`);
    if (ev.asks_card) add("bad", "Asks for money", "The page asks for your card number.");
    if (ev.asks_password) add(ev.brand ? "bad" : "warn", "Asks for login", "The page asks for a password.");
    if (ev.domain_age_days != null) {
      const d = ev.domain_age_days;
      add(d < 30 ? "bad" : d < 180 ? "warn" : "good", "Website age", `This website was registered ${ageText(d)}.`);
    }
    if (ev.redirects > 0) add("warn", "Detour", `The link bounced through ${ev.redirects} other address${ev.redirects > 1 ? "es" : ""} before landing.`);
    if (ev.https === false) add("warn", "No encryption", "The connection isn't encrypted (no https).");
    if (ev.https === true) add("good", "Encrypted", "The connection is encrypted (https).");
    if (ev.load_error) add("warn", "Couldn't load", `Our browser couldn't open it: ${ev.load_error}.`);
    if (ev.final_domain) add("info", "Destination", `The link ends up on ${ev.final_domain}.`);
    return out;
  }

  // ------------------------------------------------------------ case file
  function caseShell(id, url, created) {
    const c = el("article", "case");
    c.dataset.tab = id ? `Case ${caseNo(id)}` : "Case";
    const head = el("div", "case-head");
    head.append(el("span", "url", url || "Message without a link"), el("span", null, when(created)));
    const timer = el("span", "timer", "");
    head.append(timer);
    const body = el("div", "case-body");
    c.append(head, body);
    return { c, body, timer };
  }

  function stampEl(level, cls = "") {
    return el("span", `stamp ${level} ${cls}`.trim(), (LEVELS[level] || LEVELS.unknown).stamp);
  }

  // Fills a case body with the finished verdict.
  function renderVerdict(shell, check, { compact = false } = {}) {
    const v = check.verdict || {};
    const level = LEVELS[v.level] ? v.level : "unknown";
    const { c, body, timer } = shell;
    if (check.seconds_to_verdict) timer.textContent = `inspected in ${check.seconds_to_verdict.toFixed(1)} s`;
    c.classList.add("impact");
    body.replaceChildren();

    const top = el("div", "verdict-top");
    const words = el("div");
    words.append(el("h2", "headline", v.headline || ""), el("p", "explanation", v.explanation || ""));
    top.append(words, stampEl(level));
    body.append(top);
    if (compact) return;

    if (v.advice) {
      const note = el("div", "todo");
      note.append(el("b", null, "What to do"), document.createTextNode(v.advice));
      body.append(note);
    }

    const list = exhibits(check.evidence);
    const chain = (check.evidence && check.evidence.chain) || [];
    if (list.length || check.has_screenshot) {
      const ev = el("div", "evidence");
      const left = el("div");
      if (list.length) {
        left.append(el("h3", "section-title", "Evidence"));
        const ul = el("ul", "exhibits");
        list.forEach((x, i) => {
          const li = el("li", `exhibit ${x.tone}`);
          li.style.setProperty("--i", i);
          li.style.setProperty("--r", `${(i % 2 ? 1 : -1) * (0.3 + (i % 3) * 0.25)}deg`);
          li.append(el("small", null, `Exhibit ${String.fromCharCode(65 + i)} · ${x.label}`), document.createTextNode(x.text));
          ul.append(li);
        });
        left.append(ul);
      }
      if (chain.length > 1) {
        left.append(el("h3", "section-title", "Route the link took"));
        const route = el("div", "route");
        chain.forEach((u, i) => {
          if (i) route.append(el("span", "arrow"));
          const hop = el("span", "hop", hostPath(u));
          hop.title = u;
          route.append(hop);
        });
        left.append(route);
      }
      ev.append(left);
      if (check.has_screenshot) {
        const fig = el("figure", "polaroid");
        const img = el("img");
        img.alt = "Screenshot of the website, taken by the sealed browser";
        img.loading = "lazy";
        img.src = `/api/checks/${check.id}/screenshot`;
        fig.append(img, el("figcaption", null, "what you would have seen"));
        ev.append(fig);
      }
      body.append(ev);
    }

    if (check.id) {
      const actions = el("div", "case-actions");
      const share = el("button", "btn ghost", "Copy link to this report");
      share.type = "button";
      share.addEventListener("click", async () => {
        const link = `${location.origin}/c/${check.id}`;
        try { await navigator.clipboard.writeText(link); share.textContent = "Link copied. Send it to family."; }
        catch (_) { prompt("Copy this link:", link); }
      });
      actions.append(share);
      body.append(actions);
    }
  }

  // Shows a pending case and follows it until the verdict is in.
  function track(id, url, container, created) {
    const shell = caseShell(id, url, created);
    const insp = el("div", "inspecting");
    const sil = el("div", "sil");
    for (let i = 0; i < 5; i++) sil.append(el("i"));
    sil.append(el("span", "glass"));
    const log = el("ol", "log");
    const lines = [
      el("li", null, url ? "Sealed browser dispatched to the link" : "Reading the message"),
      el("li", "hidden", "Evidence collected, weighing it"),
      el("li", "hidden", "Writing up the verdict"),
    ];
    log.append(...lines);
    insp.append(sil, log);
    shell.body.append(insp);
    container.append(shell.c);

    const set = (n) => lines.forEach((li, i) => { li.className = i < n ? "ok" : i === n ? "on" : "hidden"; });
    set(0);
    const t0 = performance.now();
    const clock = setInterval(() => { shell.timer.textContent = `${((performance.now() - t0) / 1000).toFixed(1)} s`; }, 100);

    const poll = async () => {
      try {
        const r = await fetch(`/api/checks/${id}`);
        if (r.status === 404) { clearInterval(clock); shell.body.replaceChildren(el("p", "error", "This report doesn't exist or has expired (reports are kept for 7 days).")); return; }
        const c = await r.json();
        if (c.stage === "judging") set(1);
        if (c.status === "done") { set(3); clearInterval(clock); setTimeout(() => renderVerdict(shell, c), 250); return; }
        if (c.status === "timed_out") { clearInterval(clock); renderVerdict(shell, { ...c, verdict: timedOut() }); return; }
      } catch (_) { /* network blip: keep polling */ }
      if (performance.now() - t0 > 6 * 60 * 1000) { clearInterval(clock); renderVerdict(shell, { verdict: timedOut() }); return; }
      setTimeout(poll, 1200);
    };
    poll();
    return shell;
  }

  function timedOut() {
    return {
      level: "unknown",
      headline: "We couldn't finish inspecting this link",
      explanation: "Our sealed browser didn't get an answer in time.",
      advice: "Treat it as suspicious: don't tap the link. Contact the company using a number or website you already know.",
    };
  }

  function mountLogo() {
    document.querySelectorAll("[data-logo]").forEach((n) => (n.innerHTML = LOGO));
  }

  return { LEVELS, el, caseNo, when, caseShell, renderVerdict, track, stampEl, mountLogo };
})();
