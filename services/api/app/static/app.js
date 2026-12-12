// Check page: one scanner bar for text, links, screenshots and QR photos.
UI.chrome();
const { el } = UI;
const form = document.getElementById("form");
const textBox = document.getElementById("text");
const fileInput = document.getElementById("file");
const results = document.getElementById("results");
const button = document.getElementById("go");
const chip = document.getElementById("chip");

// The text box grows with what's pasted; Enter scans, Shift+Enter is a new line.
const grow = () => { textBox.style.height = "auto"; textBox.style.height = `${textBox.scrollHeight}px`; };
textBox.addEventListener("input", grow);
textBox.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

function setFile(f) {
  if (f) { const dt = new DataTransfer(); dt.items.add(f); fileInput.files = dt.files; } else fileInput.value = "";
  chip.classList.toggle("on", !!f);
  document.getElementById("chip-name").textContent = f ? f.name : "";
  textBox.placeholder = f ? "image attached, press Scan" : "paste a message or link…";
}
fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
document.getElementById("chip-x").addEventListener("click", () => setFile(null));
["dragenter", "dragover"].forEach((ev) => form.addEventListener(ev, (e) => { e.preventDefault(); form.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => form.addEventListener(ev, () => form.classList.remove("over")));
form.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); });
textBox.addEventListener("paste", (e) => {   // pasting a screenshot works too
  const f = [...(e.clipboardData?.files || [])].find((x) => x.type.startsWith("image/"));
  if (f) { e.preventDefault(); setFile(f); }
});

fetch("/api/config").then((r) => r.json()).then(({ samples }) => {
  if (!samples || !samples.length) return;
  const box = document.getElementById("samples");
  box.append(el("span", null, "try"));
  for (const s of samples) {
    const b = el("button", "chip", s.label);
    b.type = "button";
    b.addEventListener("click", () => { setFile(null); textBox.value = s.text; grow(); textBox.focus(); });
    box.append(b);
  }
}).catch(() => {});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = fileInput.files[0];
  const text = textBox.value.trim();
  if (!f && !text) { textBox.focus(); return; }
  let req;
  if (f) {
    const fd = new FormData();
    fd.append("file", f);
    req = fetch("/api/images", { method: "POST", body: fd });
  } else {
    req = fetch("/api/checks", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
  }
  button.disabled = true;
  form.classList.add("busy");
  results.replaceChildren();
  try {
    const r = await req;
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
    if (data.found) {
      const note = el("div", "found glass");
      const q = data.found.qr_codes;
      note.append(q ? `Found ${q} QR code${q > 1 ? "s" : ""} in the image` : "Text read from the image");
      if (data.found.text) note.append(el("p", null, data.found.text));
      results.append(note);
    }
    data.checks.forEach((c) => UI.track(c.id, c.url, results));
    setTimeout(() => results.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
  } catch (err) {
    results.append(el("p", "error", err.message));
  } finally {
    button.disabled = false;
    form.classList.remove("busy");
  }
});
