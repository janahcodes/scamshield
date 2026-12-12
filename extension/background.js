// ScamShield service worker: the only part that talks to the API.
// Content scripts send it the links they see; it answers with what is known
// about each one. Only link addresses leave the browser, never message text.
const DEFAULTS = { apiBase: "http://localhost:8090", enabled: true,
  sites: { whatsapp: true, instagram: true, gmail: true } };
const RESULT_TTL_MS = 6 * 60 * 60 * 1000;

async function settings() {
  const s = await chrome.storage.sync.get(["apiBase", "enabled", "sites"]);
  return { ...DEFAULTS, ...s, sites: { ...DEFAULTS.sites, ...(s.sites || {}) } };
}

// url -> {id, status, verdict, final_domain, at}; kept in session storage so it survives
// the service worker being stopped, but not a browser restart.
async function known() {
  return (await chrome.storage.session.get("results")).results || {};
}

async function remember(updates) {
  const results = { ...(await known()), ...updates };
  await chrome.storage.session.set({ results });
}

async function bump(key, n) {
  if (!n) return;
  const s = await chrome.storage.local.get(key);
  await chrome.storage.local.set({ [key]: (s[key] || 0) + n });
}

async function post(apiBase, urls) {
  const r = await fetch(`${apiBase}/api/links`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ urls }),
  });
  if (!r.ok) throw new Error(`API ${r.status}`);
  return (await r.json()).checks;
}

async function refresh(apiBase, id) {
  const r = await fetch(`${apiBase}/api/checks/${id}`);
  if (!r.ok) return null;
  return r.json();
}

// Returns {url: {id, status, verdict, report}} for every url asked about.
async function lookup(urls) {
  const { apiBase, enabled } = await settings();
  if (!enabled) return {};
  const now = Date.now();
  const cache = await known();
  const fresh = {}, toSend = [], toPoll = [];
  for (const u of urls) {
    const c = cache[u];
    if (!c || now - c.at > RESULT_TTL_MS) toSend.push(u);
    else if (c.status !== "done") toPoll.push(u);
  }
  for (let i = 0; i < toSend.length; i += 20) {   // API batch limit
    for (const c of await post(apiBase, toSend.slice(i, i + 20))) {
      fresh[c.url] = { id: c.id, status: c.status, verdict: c.verdict || null, final_domain: c.final_domain || null, at: now };
    }
  }
  // Ask the API's normalised URL back under the address the page used.
  toSend.forEach((u) => {
    if (fresh[u]) return;
    const match = Object.entries(fresh).find(([k]) => sameLink(k, u));
    if (match) fresh[u] = match[1];
  });
  for (const u of toPoll) {
    const c = await refresh(apiBase, cache[u].id);
    if (c) fresh[u] = { id: c.id, status: c.status, verdict: c.verdict, final_domain: c.evidence?.final_domain || null, at: cache[u].at };
  }
  await remember(fresh);
  const all = { ...cache, ...fresh };
  const out = {};
  let flagged = 0;
  for (const u of urls) {
    const c = all[u];
    if (!c) continue;
    out[u] = { ...c, report: `${apiBase}/c/${c.id}` };
    if (fresh[u] && c.status === "done" && cache[u]?.status !== "done" &&
        ["dangerous", "suspicious"].includes(c.verdict?.level)) flagged++;
  }
  await bump("checked", toSend.length);
  await bump("flagged", flagged);
  return out;
}

function sameLink(a, b) {
  try {
    const x = new URL(a), y = new URL(b.includes("://") ? b : `http://${b}`);
    return x.host === y.host.toLowerCase() && x.pathname === (y.pathname || "/") && x.search === y.search;
  } catch (_) { return false; }
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type === "lookup") {
    lookup(msg.urls).then(reply, (e) => reply({ error: String(e) }));
    return true; // async reply
  }
  if (msg.type === "settings") {
    settings().then(reply);
    return true;
  }
  return false;
});
