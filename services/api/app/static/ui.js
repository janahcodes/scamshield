// Shared rendering for the check page, the report page and the wall.
// Server text is always inserted with textContent, never as HTML.
const UI = (() => {
  const LEVELS = {
    dangerous: { label: "Dangerous", short: "Scam" },
    suspicious: { label: "Suspicious", short: "Suspicious" },
    likely_safe: { label: "Looks safe", short: "Looks safe" },
    unknown: { label: "Not verified", short: "Not verified" },
  };
  // Domain endings that are cheap and common in scam campaigns.
  const RISKY_ENDINGS = new Set(["top", "xyz", "click", "shop", "live", "icu", "buzz", "rest", "cfd", "sbs", "online", "site", "info", "vip", "cc", "support", "help"]);

  const LOGO = '<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 3l10 3.8v7.4c0 6.6-4.2 11.5-10 14-5.8-2.5-10-7.4-10-14V6.8z" fill="none" stroke="#f2eee8" stroke-width="1.6"/><path d="M9 16h14" stroke="#ff8a4c" stroke-width="1.6" stroke-linecap="round"/><circle cx="16" cy="16" r="2.2" fill="#ff8a4c"/></svg>';

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  const levelOf = (v) => (v && LEVELS[v.level] ? v.level : "unknown");
  const ageText = (d) => d < 1 ? "today" : d < 60 ? `${d} day${d === 1 ? "" : "s"} ago` : d < 730 ? `${Math.round(d / 30)} months ago` : `${Math.round(d / 365)} years ago`;
  const short = (u) => { try { const x = new URL(u); return x.host + (x.pathname === "/" ? "" : x.pathname); } catch (_) { return u; } };

  // A 0-100 "risk index" derived from the rule points behind the verdict.
  function risk(v) {
    const level = levelOf(v);
    const pts = ((v && v.reasons) || []).reduce((s, r) => s + (r.points || 0), 0);
    if (level === "dangerous") return Math.min(99, 80 + pts * 2);
    if (level === "suspicious") return Math.min(79, 50 + pts * 4);
    if (level === "likely_safe") return Math.min(20, 4 + pts * 4);
    return 35;
  }

  function evidence(ev) {
    const out = [];
    if (!ev) return out;
    const add = (tone, text) => out.push({ tone, text });
    if (ev.feed_match) add("bad", "On a public list of known scam sites");
    if (ev.brand) add("bad", `Uses the name ${ev.brand}, but isn't ${ev.brand}'s website`);
    if (ev.asks_card) add("bad", "Asks for your card number");
    if (ev.asks_password) add(ev.brand ? "bad" : "warn", "Asks for a password");
    if (ev.domain_age_days != null) {
      const d = ev.domain_age_days;
      add(d < 30 ? "bad" : d < 180 ? "warn" : "good", `Website registered ${ageText(d)}`);
    }
    if (ev.redirects > 0) add("warn", `Bounced through ${ev.redirects} other address${ev.redirects > 1 ? "es" : ""}`);
    if (ev.https === false) add("warn", "Connection isn't encrypted");
    if (ev.https === true && !out.length) add("good", "Connection is encrypted");
    if (ev.load_error) add("warn", `Couldn't load: ${ev.load_error}`);
    return out;
  }

  // ------------------------------------------------------ link scanner bar
  // The link split into parts; once the verdict is in, the parts that give
  // it away light up and a note says why.
  function linebar(url) {
    const bar = el("div", "linebar");
    const parts = {};
    if (!url) { bar.textContent = "Message without a link"; return { bar, parts }; }
    let u;
    try { u = new URL(url); } catch (_) { bar.textContent = url; return { bar, parts }; }
    const labels = u.hostname.split(".");
    const ending = labels.length > 1 ? labels.pop() : "";
    parts.scheme = el("span", "seg", `${u.protocol}//`);
    parts.name = el("span", "seg", labels.join("."));
    parts.ending = ending ? el("span", "seg", `.${ending}`) : null;
    bar.append(parts.scheme, parts.name);
    if (parts.ending) bar.append(parts.ending);
    bar.append(document.createTextNode((u.port ? `:${u.port}` : "") + u.pathname + u.search));
    parts.endingText = ending;
    return { bar, parts };
  }

  function markLink(parts, check) {
    const level = levelOf(check.verdict);
    const ev = check.evidence || {};
    const notes = [];
    if (!parts.name || !["dangerous", "suspicious"].includes(level)) return notes;
    const name = parts.name.textContent;
    if (ev.brand || ev.feed_match || (ev.domain_age_days != null && ev.domain_age_days < 30)) {
      parts.name.classList.add("hit");
      notes.push([name, ev.brand ? `not ${ev.brand}'s website` : ev.feed_match ? "a known scam site" : `registered ${ageText(ev.domain_age_days)}`]);
    }
    if (parts.ending && RISKY_ENDINGS.has(parts.endingText)) {
      parts.ending.classList.add("hit");
      notes.push([`.${parts.endingText}`, "cheap ending often used by scam sites"]);
    }
    if (ev.https === false) {
      parts.scheme.classList.add("hit");
      notes.push(["http://", "no encryption"]);
    }
    return notes.slice(0, 3);
  }

  // ------------------------------------------------------------- results
  function shell(check) {
    const card = el("article", "result glass");
    const head = el("div", "r-head");
    const { bar, parts } = linebar(check.url);
    const status = el("span", "status", "");
    head.append(bar, status);
    const body = el("div");
    card.append(head, body);
    return { card, bar, parts, status, body, url: check.url };
  }

  function levelPill(level) {
    return el("span", `pill level ${level}`, LEVELS[level].label);
  }

  function render(sh, check) {
    const v = check.verdict || {};
    const level = levelOf(v);
    sh.bar.querySelector(".sweep")?.remove();
    sh.status.textContent = check.seconds_to_verdict ? `done in ${check.seconds_to_verdict.toFixed(1)} s` : "";
    const notes = markLink(sh.parts, check);
    sh.body.replaceChildren();
    if (notes.length) {
      const ul = el("ul", "notes");
      for (const [part, why] of notes) {
        const li = el("li");
        li.append("↳ ", el("b", null, part), `  ${why}`);
        ul.append(li);
      }
      sh.body.append(ul);
    }

    const grid = el("div", "r-body");
    const main = el("div");
    const score = el("div", "score");
    const meta = el("div");
    meta.append(levelPill(level), el("span", "pill", "risk index / 100"));
    score.append(el("b", null, String(risk(v))), meta);
    main.append(score, el("h2", "verdict-title", v.headline || ""), el("p", "explain", v.explanation || ""));
    if (v.advice) {
      const a = el("div", "advice");
      a.append(el("small", null, "What to do"), document.createTextNode(v.advice));
      main.append(a);
    }
    grid.append(main);

    const side = el("div", "side");
    const items = evidence(check.evidence);
    if (items.length) {
      const p = el("div", "panel");
      p.append(el("h3", null, `Evidence · ${items.length}`));
      const ul = el("ul", "ev");
      items.forEach((x, i) => { const li = el("li", x.tone, x.text); li.style.setProperty("--i", i); ul.append(li); });
      p.append(ul);
      side.append(p);
    }
    if (check.has_screenshot && check.id) {
      const p = el("div", "panel");
      p.append(el("h3", null, "What the page showed"));
      const img = el("img", "shot");
      img.alt = "Screenshot taken by the sealed browser";
      img.loading = "lazy";
      img.src = `/api/checks/${check.id}/screenshot`;
      img.addEventListener("click", () => img.classList.toggle("big"));
      p.append(img);
      side.append(p);
    }
    if (side.children.length) grid.append(side);
    else grid.style.gridTemplateColumns = "1fr";
    sh.body.append(grid);

    const r = route(check.evidence);
    if (r) sh.body.append(r);

    if (check.id) {
      const actions = el("div", "r-actions");
      const share = el("button", "ghost", "Copy link to this report");
      share.type = "button";
      share.addEventListener("click", async () => {
        const link = `${location.origin}/c/${check.id}`;
        try { await navigator.clipboard.writeText(link); share.textContent = "Link copied"; }
        catch (_) { prompt("Copy this link:", link); }
      });
      actions.append(share);
      sh.body.append(actions);
    }
  }

  // The path the link really took, drawn as one line; the glowing point is
  // where it landed.
  function route(ev) {
    const chain = (ev && ev.chain) || [];
    if (chain.length < 2) return null;
    const n = chain.length;
    const box = el("div", "route");
    box.style.setProperty("--n", n);
    const labels = el("div", "labels"), marks = el("div", "marks");
    chain.forEach((u, i) => {
      const s = el("span", null, short(u)); s.title = u; labels.append(s);
      const last = i === n - 1;
      marks.append(el("span", null, i === 0 ? "the link" : last ? (ev.asks_card ? "card form" : ev.asks_password ? "login form" : "landed") : "redirect"));
    });
    const W = 1000, H = 64;
    const pts = chain.map((_, i) => [((i + 0.5) / n) * W, i === n - 1 ? 12 : 44 + (i % 2 ? -10 : 6)]);
    let d = `M0 ${pts[0][1] + 4}`;
    let prev = [0, pts[0][1] + 4];
    for (const p of [...pts, [W, pts[n - 1][1] + 26]]) {
      const cx = (prev[0] + p[0]) / 2;
      d += ` C ${cx} ${prev[1]}, ${cx} ${p[1]}, ${p[0]} ${p[1]}`;
      prev = p;
    }
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("preserveAspectRatio", "none");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", d);
    path.setAttribute("vector-effect", "non-scaling-stroke");
    const end = pts[n - 1];
    const line = document.createElementNS(svg.namespaceURI, "line");
    Object.entries({ x1: end[0], y1: end[1], x2: end[0], y2: H, "vector-effect": "non-scaling-stroke" }).forEach(([k, v]) => line.setAttribute(k, v));
    svg.append(path, line);
    const wrap = el("div");
    wrap.style.position = "relative";
    const dot = el("span");
    Object.assign(dot.style, { position: "absolute", left: `calc(${(end[0] / W) * 100}% - 6px)`, top: `${end[1] - 6}px`, width: "12px", height: "12px", borderRadius: "50%", background: "#fff", boxShadow: "0 0 14px 3px rgba(255,138,76,.8)" });
    wrap.append(svg, dot);
    labels.querySelectorAll("span").forEach((s) => (s.style.textAlign = "center"));
    marks.querySelectorAll("span").forEach((s) => (s.style.textAlign = "center"));
    box.append(labels, wrap, marks);
    return box;
  }

  // Shows a pending check and follows it until the verdict is in.
  function track(id, url, container) {
    const sh = shell({ url });
    sh.bar.append(el("span", "sweep"));
    const steps = el("div", "steps");
    const s = [url ? "Opening it in a sealed browser" : "Reading the message", "Weighing the evidence", "Writing the verdict"].map((t) => el("span", null, t));
    steps.append(...s);
    sh.body.append(steps);
    container.append(sh.card);
    const set = (k) => s.forEach((x, i) => (x.className = i < k ? "ok" : i === k ? "on" : ""));
    set(0);
    const t0 = performance.now();
    const clock = setInterval(() => (sh.status.textContent = `${((performance.now() - t0) / 1000).toFixed(1)} s`), 100);
    const stop = () => clearInterval(clock);
    const poll = async () => {
      try {
        const r = await fetch(`/api/checks/${id}`);
        if (r.status === 404) { stop(); sh.bar.querySelector(".sweep")?.remove(); sh.body.replaceChildren(el("p", "error", "This report doesn't exist or has expired (reports are kept for 7 days).")); return; }
        const c = await r.json();
        if (c.stage === "judging") set(1);
        if (c.status === "done") { set(3); stop(); setTimeout(() => render(sh, c), 300); return; }
        if (c.status === "timed_out") { stop(); render(sh, { ...c, verdict: timedOut() }); return; }
      } catch (_) { /* network blip: keep polling */ }
      if (performance.now() - t0 > 6 * 60 * 1000) { stop(); render(sh, { url, verdict: timedOut() }); return; }
      setTimeout(poll, 1000);
    };
    poll();
  }

  function show(check, container) {
    const sh = shell(check);
    container.append(sh.card);
    render(sh, check);
  }

  function timedOut() {
    return {
      level: "unknown",
      headline: "We couldn't finish checking this link",
      explanation: "The sealed browser didn't get an answer in time.",
      advice: "Treat it as suspicious: don't tap it. Contact the company using a number or website you already know.",
    };
  }

  // Background sky and logo, shared by every page.
  function chrome() {
    const sky = el("div", "sky");
    sky.setAttribute("aria-hidden", "true");
    sky.append(el("i"), el("i"), el("i"));
    document.body.prepend(sky);
    document.querySelectorAll("[data-logo]").forEach((n) => (n.innerHTML = LOGO));
  }

  return { LEVELS, el, levelOf, levelPill, risk, short, track, show, chrome };
})();
