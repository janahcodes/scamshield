// Check page: hand in a message, then follow each link's case file live.
UI.mountLogo();
const { el } = UI;
const form = document.getElementById("form");
const textBox = document.getElementById("text");
const results = document.getElementById("results");
const button = document.getElementById("go");

// "Try an example" tags (fictional demo pages, served by the API config).
fetch("/api/config").then((r) => r.json()).then(({ samples }) => {
  if (!samples || !samples.length) return;
  const box = document.getElementById("samples");
  box.append(el("span", null, "Try one:"));
  for (const s of samples) {
    const b = el("button", "tag", s.label);
    b.type = "button";
    b.addEventListener("click", () => { document.querySelector('.tab[data-mode="text"]').click(); textBox.value = s.text; textBox.focus(); });
    box.append(b);
  }
}).catch(() => {});

// Paste text / upload an image
const fileInput = document.getElementById("file");
let mode = "text";
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  mode = t.dataset.mode;
  document.querySelectorAll(".tab").forEach((x) => { x.classList.toggle("on", x === t); x.setAttribute("aria-selected", x === t); });
  document.querySelectorAll(".pane").forEach((p) => { p.hidden = p.dataset.pane !== mode; });
}));
function showFile(f) {
  document.getElementById("drop-title").textContent = f ? f.name : "Drop a screenshot here, or tap to choose one";
  document.getElementById("drop").classList.toggle("has", !!f);
}
fileInput.addEventListener("change", () => showFile(fileInput.files[0]));
const drop = document.getElementById("drop");
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  if (e.dataTransfer.files[0]) { fileInput.files = e.dataTransfer.files; showFile(fileInput.files[0]); }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  let req;
  if (mode === "image") {
    const f = fileInput.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    req = fetch("/api/images", { method: "POST", body: fd });
  } else {
    const text = textBox.value.trim();
    if (!text) return;
    req = fetch("/api/checks", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
  }
  button.disabled = true;
  results.replaceChildren();
  try {
    const r = await req;
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
    if (data.found) {
      const note = el("div", "found");
      const q = data.found.qr_codes;
      note.append(el("b", null, q ? `Found ${q} QR code${q > 1 ? "s" : ""} in your picture` : "Text we read from your picture"));
      if (data.found.text) note.append(el("p", "mono", data.found.text));
      results.append(note);
    }
    data.checks.forEach((c) => UI.track(c.id, c.url, results));
    setTimeout(() => results.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  } catch (err) {
    results.append(el("p", "error", err.message));
  } finally {
    button.disabled = false;
  }
});
