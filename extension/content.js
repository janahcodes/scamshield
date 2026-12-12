// ScamShield content script: finds links in WhatsApp Web, Instagram and Gmail,
// marks each one with a small stamp, and stops the click when a link has been
// found dangerous. It also catches disguised links: link text that shows one
// address while the link really goes somewhere else, a classic email trick.
(() => {
  // Which site this is, for the per-site switches in the popup. The demo
  // pages say which real site they stand in for.
  const SITE = { "web.whatsapp.com": "whatsapp", "www.instagram.com": "instagram", "mail.google.com": "gmail" }[location.hostname]
    || document.documentElement.dataset.ssDemo || "whatsapp";
  const LABEL = { dangerous: "Dangerous", suspicious: "Suspicious", likely_safe: "Looks safe", unknown: "Not verified" };
  // Big, well-known sites are not sent for checking. Exact host or a
  // subdomain only: "paypal.com.secure-login.top" does not count as paypal.com.
  const SKIP = ["google.com", "youtube.com", "gmail.com", "whatsapp.com", "whatsapp.net", "wa.me", "instagram.com",
    "facebook.com", "fbcdn.net", "cdninstagram.com", "microsoft.com", "apple.com", "wikipedia.org", "gstatic.com",
    "googleusercontent.com"];
  // Social sites wrap outgoing links in their own redirector; check the real target.
  // (Instagram DMs and bios use l.instagram.com; Gmail sometimes uses google.com/url.)
  const WRAPPERS = { "l.instagram.com": "u", "l.facebook.com": "u", "lm.facebook.com": "u", "www.google.com": "q" };

  const state = new WeakMap();      // <a> -> real url
  const results = new Map();        // url -> result from the service worker
  const pending = new Set();
  let enabled = true;

  function realUrl(a) {
    let u;
    try { u = new URL(a.href); } catch (_) { return null; }
    const param = WRAPPERS[u.hostname];
    if (param && u.searchParams.get(param)) {
      try { u = new URL(u.searchParams.get(param)); } catch (_) { return null; }
    }
    if (!/^https?:$/.test(u.protocol)) return null;
    const host = u.hostname.toLowerCase();
    if (SKIP.some((d) => host === d || host.endsWith("." + d))) return null;
    u.hash = "";
    return u.toString();
  }

  function badgeFor(a) {
    let b = a.nextElementSibling;
    if (b && b.classList.contains("ss-badge")) return b;
    b = document.createElement("span");
    b.className = "ss-badge ss-checking";
    b.textContent = "Checking";
    b.tabIndex = 0;
    a.after(b);
    return b;
  }

  // ---- disguised links ------------------------------------------------
  // The address written in the link's text, if the text is an address.
  function shownHost(a) {
    const t = (a.textContent || "").trim();
    if (!t || t.length > 200 || /\s/.test(t)) return null;
    const m = t.match(/^(?:https?:\/\/)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:[/:?#]|$)/i);
    return m ? m[1].toLowerCase().replace(/^www\./, "") : null;
  }
  const sameSite = (shown, real) => shown === real || shown.endsWith("." + real) || real.endsWith("." + shown);

  // The verdict to show for this <a>: the service's, raised to Suspicious
  // when the text names a different site from where the link really ends up.
  // "Really ends up" is the sandbox's final address after every redirect, so
  // an email's click-tracking redirect back to the same site is not flagged.
  // The link text is compared here in the browser and is never sent anywhere.
  function verdictFor(a, r) {
    const v = r.verdict || {};
    const shown = shownHost(a), real = r.final_domain;
    if (!shown || !real || sameSite(shown, real)) return v;
    const note = `The link text shows ${shown}, but it actually takes you to ${real}.`;
    if (v.level === "dangerous" || v.level === "suspicious") return { ...v, explanation: `${note} ${v.explanation || ""}`.trim() };
    return { level: "suspicious", headline: "This link is disguised",
      explanation: `${note} Scam emails do this to make a fake site look like one you trust.`,
      advice: `If you need ${shown}, type the address yourself instead of using this link.` };
  }

  function paint(a, url) {
    const r = results.get(url);
    const b = badgeFor(a);
    if (!r || r.status !== "done") {
      b.className = "ss-badge ss-checking";
      b.textContent = r && r.status === "timed_out" ? LABEL.unknown : "Checking";
      return;
    }
    const v = verdictFor(a, r);
    const level = v.level || "unknown";
    b.className = `ss-badge ss-${level}`;
    b.textContent = v.headline === "This link is disguised" ? "Disguised" : (LABEL[level] || LABEL.unknown);
    b.title = v.headline || "";
    a.dataset.ssLevel = level;
  }

  function popover(badge, a, url) {
    closePopover();
    const r = results.get(url);
    if (!r || r.status !== "done") return;
    const v = verdictFor(a, r);
    const p = document.createElement("div");
    p.className = `ss-pop ss-${v.level}`;
    const h = document.createElement("b"); h.textContent = v.headline || "";
    const e = document.createElement("p"); e.textContent = v.explanation || "";
    const l = document.createElement("a"); l.href = r.report; l.target = "_blank"; l.rel = "noopener"; l.textContent = "See the full report";
    p.append(h, e, l);
    document.body.append(p);
    const rect = badge.getBoundingClientRect();
    p.style.top = `${Math.min(window.innerHeight - p.offsetHeight - 10, rect.bottom + 8)}px`;
    p.style.left = `${Math.max(10, Math.min(window.innerWidth - p.offsetWidth - 10, rect.left))}px`;
  }
  function closePopover() { document.querySelectorAll(".ss-pop").forEach((p) => p.remove()); }

  // Full-page warning when someone clicks a link we've found dangerous or suspicious.
  function warn(a, url) {
    const r = results.get(url);
    const v = verdictFor(a, r);
    const wrap = document.createElement("div");
    wrap.className = "ss-stop";
    wrap.innerHTML = `<div class="ss-card" role="alertdialog" aria-modal="true">
      <span class="ss-stamp"></span><h2></h2><p class="ss-exp"></p><p class="ss-adv"></p>
      <div class="ss-actions"><button class="ss-back">Don't open it</button><a class="ss-report" target="_blank" rel="noopener">See why</a></div>
      <button class="ss-anyway">I understand the risk, open it anyway</button></div>`;
    wrap.querySelector(".ss-stamp").textContent = `ScamShield · ${LABEL[v.level] || ""}`;
    wrap.querySelector(".ss-stamp").classList.add(`ss-${v.level}`);
    wrap.querySelector("h2").textContent = v.headline || "ScamShield stopped this link";
    wrap.querySelector(".ss-exp").textContent = v.explanation || "";
    wrap.querySelector(".ss-adv").textContent = v.advice || "";
    wrap.querySelector(".ss-report").href = r.report;
    const close = () => wrap.remove();
    wrap.querySelector(".ss-back").addEventListener("click", close);
    wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
    wrap.querySelector(".ss-anyway").addEventListener("click", () => { close(); window.open(a.href, "_blank", "noopener"); });
    document.body.append(wrap);
    wrap.querySelector(".ss-back").focus();
  }

  document.addEventListener("click", (e) => {
    const badge = e.target.closest && e.target.closest(".ss-badge");
    if (badge) {
      e.preventDefault(); e.stopPropagation();
      const a = badge.previousElementSibling;
      if (a && state.has(a)) popover(badge, a, state.get(a));
      return;
    }
    if (!e.target.closest || !e.target.closest(".ss-pop")) closePopover();
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a || !state.has(a)) return;
    const level = a.dataset.ssLevel;
    if (level === "dangerous" || level === "suspicious") {
      e.preventDefault(); e.stopImmediatePropagation();
      warn(a, state.get(a));
    }
  }, true); // capture: runs before the chat app's own handlers

  function scan(root) {
    if (!enabled) return;
    const links = root.querySelectorAll ? root.querySelectorAll("a[href]") : [];
    for (const a of links) {
      if (state.has(a) || a.closest(".ss-pop, .ss-stop")) continue;
      const url = realUrl(a);
      if (!url) continue;
      state.set(a, url);
      paint(a, url);
      if (!results.has(url)) pending.add(url);
    }
    schedule();
  }

  let timer = null;
  function schedule(delay = 400) {   // batch links that appear together
    if (!timer) timer = setTimeout(flush, delay);
  }

  async function flush() {
    timer = null;
    const waiting = [...results.entries()].filter(([, r]) => r.status === "queued").map(([u]) => u);
    const urls = [...new Set([...pending, ...waiting])];
    pending.clear();
    if (!urls.length) return;
    let answer;
    try { answer = await chrome.runtime.sendMessage({ type: "lookup", urls }); } catch (_) { return; }
    if (!answer || answer.error) { urls.forEach((u) => pending.add(u)); schedule(5000); return; }
    for (const [u, r] of Object.entries(answer)) results.set(u, r);
    document.querySelectorAll("a[href]").forEach((a) => { if (state.has(a)) paint(a, state.get(a)); });
    if ([...results.values()].some((r) => r.status === "queued")) schedule(2500);
  }

  chrome.runtime.sendMessage({ type: "settings" }).then((s) => {
    enabled = s ? s.enabled && (s.sites || {})[SITE] !== false : true;
    if (!enabled) return;
    scan(document);
    new MutationObserver((muts) => {
      for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1) scan(n.matches?.("a[href]") ? n.parentNode : n);
    }).observe(document.body, { childList: true, subtree: true });
  });
})();
