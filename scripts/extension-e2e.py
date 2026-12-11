"""End-to-end test of the browser extension against the local stack.

Runs inside the sandbox image (it has Playwright and Chromium), on the
compose network so it can reach the API and the demo pages:

  docker compose run --rm --no-deps -v "$PWD/extension:/ext:ro" -v "$PWD/scripts:/scripts:ro" \
      -v "$PWD/docs/images:/out" sandbox python3 /scripts/extension-e2e.py

It loads the extension, opens the demo group chat, waits for every link to
get its stamp, checks the verdicts, and clicks the scam link to make sure
the warning stops it.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

API = "http://api:8000"
CHAT = "http://demo-sites/chat.html?fresh=1"  # new links: real sandbox runs, no cache
OUT = Path("/out")


def patched_extension() -> str:
    """Same extension, allowed to reach the compose host names."""
    d = Path(tempfile.mkdtemp()) / "ext"
    shutil.copytree("/ext", d)
    m = json.loads((d / "manifest.json").read_text())
    m["host_permissions"].append(f"{API}/*")
    m["content_scripts"][0]["matches"].append("http://demo-sites/chat.html*")
    (d / "manifest.json").write_text(json.dumps(m))
    return str(d)


def main() -> int:
    ext = patched_extension()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            tempfile.mkdtemp(), channel="chromium", headless=True,
            viewport={"width": 1100, "height": 720}, device_scale_factor=1.5,
            args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
        worker.evaluate(f"chrome.storage.sync.set({{apiBase: '{API}'}})")

        page = ctx.new_page()
        page.goto(CHAT)
        page.wait_for_function("document.querySelectorAll('.msg a').length >= 4", timeout=30_000)
        t0 = time.time()
        page.wait_for_function(
            "[...document.querySelectorAll('.ss-badge')].length >= 3 && "
            "[...document.querySelectorAll('.ss-badge')].every(b => !b.classList.contains('ss-checking'))",
            timeout=240_000)
        print(f"all links stamped after {time.time() - t0:.1f} s")
        badges = page.eval_on_selector_all(".ss-badge", "bs => bs.map(b => [b.previousElementSibling.href, b.textContent])")
        for href, label in badges:
            print(f"  {label:<12} {href}")
        stamps = {href.rsplit("/", 1)[-1].split("?")[0]: label for href, label in badges}
        ok = (stamps.get("go.html") == "Dangerous" and stamps.get("signin.html") == "Dangerous"
              and stamps.get("recipes.html") == "Looks safe"
              and not any("wikipedia" in h for h, _ in badges))  # well-known sites are skipped
        page.screenshot(path=str(OUT / "extension-chat.jpg"), type="jpeg", quality=85)
        # The counters the popup shows.
        print("counters:", worker.evaluate("chrome.storage.local.get(null)"))

        pages_before = len(ctx.pages)
        page.click("a[href*='/go.html']")
        page.wait_for_selector(".ss-stop .ss-card", timeout=5_000)
        page.wait_for_timeout(600)
        stopped = len(ctx.pages) == pages_before  # the scam page didn't open
        page.screenshot(path=str(OUT / "extension-warning.jpg"), type="jpeg", quality=85)
        ctx.close()
    print("interstitial shown and link blocked:", stopped)
    print("PASS" if ok and stopped else "FAIL")
    return 0 if ok and stopped else 1


if __name__ == "__main__":
    sys.exit(main())
