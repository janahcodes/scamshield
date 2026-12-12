// Popup: on/off switch, counters, and which ScamShield server to use.
const $ = (id) => document.getElementById(id);

async function load() {
  const s = await chrome.storage.sync.get({ enabled: true, apiBase: "http://localhost:8090", sites: {} });
  const c = await chrome.storage.local.get({ checked: 0, flagged: 0 });
  $("enabled").checked = s.enabled;
  $("state").textContent = s.enabled ? "Checking links" : "Paused";
  $("api").value = s.apiBase;
  $("checked").textContent = c.checked;
  $("flagged").textContent = c.flagged;
  document.querySelectorAll("[data-site]").forEach((box) => { box.checked = s.sites[box.dataset.site] !== false; });
}

// Per-site switches: someone may want Gmail checked but not their chats.
document.querySelectorAll("[data-site]").forEach((box) => box.addEventListener("change", async () => {
  const { sites = {} } = await chrome.storage.sync.get("sites");
  sites[box.dataset.site] = box.checked;
  await chrome.storage.sync.set({ sites });
  $("state").textContent = "Saved (reload open tabs)";
}));

$("enabled").addEventListener("change", async (e) => {
  await chrome.storage.sync.set({ enabled: e.target.checked });
  $("state").textContent = e.target.checked ? "Checking links (reload open chats)" : "Paused";
});

$("save").addEventListener("click", async () => {
  let base;
  try { base = new URL($("api").value.trim()).origin; } catch (_) { $("msg").textContent = "That isn't a web address."; return; }
  // Ask the browser for access to that server only (no blanket permission up front).
  const ok = await chrome.permissions.request({ origins: [`${base}/*`] }).catch(() => false);
  if (!ok && !base.startsWith("http://localhost:8090")) { $("msg").textContent = "Permission is needed to reach that server."; return; }
  await chrome.storage.sync.set({ apiBase: base });
  $("msg").textContent = `Saved. Links will be checked by ${base}.`;
});

load();
