// Shared by the check page and the wall: icons and verdict card rendering.
// All text from the server goes in with textContent, never as HTML.
const UI = (() => {
  const LEVELS = {
    dangerous: { label: "Dangerous", risk: 4 },
    suspicious: { label: "Suspicious", risk: 3 },
    unknown: { label: "Couldn't check", risk: 2 },
    likely_safe: { label: "Looks safe", risk: 1 },
  };

  const ICONS = {
    dangerous: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/><path d="M12 7v6M12 16.5v.5" stroke-linecap="round"/></svg>',
    suspicious: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 3L2 21h20z"/><path d="M12 10v5M12 18v.5" stroke-linecap="round"/></svg>',
    likely_safe: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z"/><path d="M8 12l3 3 5-6" stroke-linecap="round"/></svg>',
    unknown: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5v.5" stroke-linecap="round"/></svg>',
    advice: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
  };

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function host(url) {
    try { return new URL(url).host; } catch (_) { return url || ""; }
  }

  function ageText(days) {
    if (days < 1) return "today";
    if (days < 60) return `${days} day${days === 1 ? "" : "s"} ago`;
    if (days < 730) return `${Math.round(days / 30)} months ago`;
    return `${Math.round(days / 365)} years ago`;
  }

  // Evidence as a list of {tone, icon, text}; tone = bad | warn | good | info.
  function facts(ev, seconds) {
    const out = [];
    if (!ev) return out;
    const add = (tone, icon, text) => out.push({ tone, icon, text });
    if (ev.feed_match) add("bad", "!", "It's on a public list of known scam websites");
    if (ev.brand) add("bad", "!", `It pretends to be ${ev.brand}, but isn't ${ev.brand}'s real website`);
    if (ev.asks_card) add("bad", "!", "It asks for your card number");
    if (ev.asks_password) add(ev.brand ? "bad" : "warn", "!", "It asks for a password");
    if (ev.domain_age_days != null) {
      const d = ev.domain_age_days;
      add(d < 30 ? "bad" : d < 180 ? "warn" : "good", d < 180 ? "!" : "✓", `The website was registered ${ageText(d)}`);
    }
    if (ev.redirects > 0) add("warn", "↪", `It bounced through ${ev.redirects} other address${ev.redirects > 1 ? "es" : ""} first`);
    if (ev.https === false) add("warn", "!", "The connection isn't encrypted (no https)");
    if (ev.https === true) add("good", "✓", "The connection is encrypted (https)");
    if (ev.load_error) add("warn", "!", `Our browser couldn't open it: ${ev.load_error}`);
    if (ev.final_domain) add("info", "→", `The link ends up on ${ev.final_domain}`);
    if (seconds) add("info", "⏱", `Checked in ${seconds.toFixed(1)} seconds`);
    return out;
  }

  // The verdict block: badge + risk meter + headline + explanation + advice.
  function verdictBlock(v, { compact = false } = {}) {
    const level = LEVELS[v.level] ? v.level : "unknown";
    const box = el("div", "verdict");
    const row = el("div", "badge-row");
    const badge = el("div", "badge");
    badge.innerHTML = ICONS[level]; // constant markup, no server text
    badge.append(el("span", null, LEVELS[level].label));
    row.append(badge);
    if (!compact) {
      const meter = el("div", "meter");
      meter.setAttribute("aria-label", `Risk ${LEVELS[level].risk} of 4`);
      for (let i = 1; i <= 4; i++) {
        const s = el("span", i <= LEVELS[level].risk ? "on" : "");
        s.style.setProperty("--i", i);
        meter.append(s);
      }
      meter.append(el("small", null, "RISK"));
      row.append(meter);
    }
    box.append(row, el("h2", "headline", v.headline || ""), el("p", "explanation", v.explanation || ""));
    if (!compact && v.advice) {
      const adv = el("p", "advice");
      adv.innerHTML = ICONS.advice;
      adv.append(el("span", null, v.advice));
      box.append(adv);
    }
    return { box, level };
  }

  function shield() {
    return '<svg viewBox="0 0 48 48" fill="none"><defs><linearGradient id="sg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#7aa8ff"/><stop offset="1" stop-color="#9b7bff"/></linearGradient></defs><path d="M24 3l17 6v12c0 11-7.5 19.5-17 24C14.5 40.5 7 32 7 21V9z" fill="url(#sg)"/><path d="M16 24l6 6 11-12" stroke="#fff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  return { LEVELS, ICONS, el, host, facts, verdictBlock, shield };
})();
