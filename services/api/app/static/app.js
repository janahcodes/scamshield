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
    data.checks.forEach((c) => UI.track(c.id, c.url, results));
    setTimeout(() => results.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  } catch (err) {
    results.append(el("p", "error", err.message));
  } finally {
    button.disabled = false;
  }
});
