#!/usr/bin/env python3
"""Accuracy evaluation: how often does ScamShield get it right?

    python scripts/evaluate.py --base http://<alb> --token "<load-test token>" \
        --phish-openphish 100 --safe-builtin

    python scripts/evaluate.py --base http://localhost:8090 --token local-loadtest-token \
        --phish-file phish.txt --safe-file safe.txt

Sends known phishing links and known legitimate links through the real
pipeline (sandbox browser, rules, model) and compares each verdict with the
label. "Dangerous" and "Suspicious" count as flagged.

Reports precision (of the links we flagged, how many were phishing),
recall (of the phishing links, how many we flagged), the false-positive
rate on legitimate sites, and the misses, so they can be discussed.

Honest-measurement notes:
- Phishing pages are taken down within hours, so many links from a feed no
  longer load. Those are counted separately and left out of the scores.
- Links taken from OpenPhish are also in the feed the verdict worker checks,
  so they are partly caught by the feed itself. "Recall without the feed"
  counts only phishing links flagged with no feed match, which is what the
  rules and the model catch on their own.
- The built-in legitimate list deliberately includes real sign-in pages
  (Google, Microsoft, PayPal...), the hardest case for false positives.

Checks use the load-test token, so they bypass the rate limit and don't
appear on the wall or the trends page. Standard library only.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import random
import time
import urllib.request
from pathlib import Path

FLAGGED = {"dangerous", "suspicious"}

# Popular legitimate sites, including real sign-in and payment pages.
SAFE_BUILTIN = [
    "https://www.google.com/", "https://accounts.google.com/", "https://www.youtube.com/",
    "https://login.microsoftonline.com/", "https://www.microsoft.com/", "https://www.apple.com/",
    "https://appleid.apple.com/", "https://www.amazon.com/", "https://www.paypal.com/signin",
    "https://www.wikipedia.org/", "https://github.com/login", "https://www.linkedin.com/login",
    "https://www.instagram.com/", "https://www.facebook.com/", "https://web.whatsapp.com/",
    "https://www.netflix.com/login", "https://www.spotify.com/", "https://www.dropbox.com/login",
    "https://www.usps.com/", "https://www.ups.com/", "https://www.fedex.com/",
    "https://www.dhl.com/", "https://www.chase.com/", "https://www.bankofamerica.com/",
    "https://www.wellsfargo.com/", "https://www.irs.gov/", "https://www.liu.edu/",
    "https://www.nytimes.com/", "https://www.bbc.com/", "https://www.reddit.com/",
    "https://stackoverflow.com/", "https://www.ebay.com/", "https://www.walmart.com/",
    "https://www.target.com/", "https://www.coinbase.com/", "https://www.venmo.com/",
    "https://cash.app/", "https://www.zelle.com/", "https://outlook.live.com/",
    "https://mail.yahoo.com/", "https://www.adobe.com/", "https://www.canva.com/",
    "https://zoom.us/signin", "https://slack.com/signin", "https://www.airbnb.com/",
    "https://www.booking.com/", "https://www.uber.com/", "https://www.doordash.com/",
    "https://www.etsy.com/", "https://www.shopify.com/",
]


def call(method: str, url: str, body: dict | None = None, token: str = "") -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json"})
    if token:
        req.add_header("x-load-test-token", token)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def read_list(path: str | None) -> list[str]:
    if not path:
        return []
    return [ln.strip() for ln in Path(path).read_text().splitlines() if ln.strip().startswith("http")]


def openphish_sample(n: int, seed: int) -> list[str]:
    with urllib.request.urlopen("https://openphish.com/feed.txt", timeout=20) as r:
        urls = [ln.strip() for ln in r.read().decode("utf-8", "ignore").splitlines() if ln.startswith("http")]
    random.Random(seed).shuffle(urls)
    return urls[:n]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="ScamShield URL")
    ap.add_argument("--token", required=True, help="load-test token (bypasses the rate limit, hides from the wall)")
    ap.add_argument("--phish-file", help="phishing links, one per line")
    ap.add_argument("--safe-file", help="legitimate links, one per line")
    ap.add_argument("--phish-openphish", type=int, default=0, help="also take N random links from the OpenPhish feed")
    ap.add_argument("--safe-builtin", action="store_true", help=f"also use the {len(SAFE_BUILTIN)} built-in legitimate sites")
    ap.add_argument("--rate", type=float, default=2, help="submissions per second")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for all verdicts")
    ap.add_argument("--seed", type=int, default=255)
    ap.add_argument("--out", default="evidence")
    args = ap.parse_args()
    base = args.base.rstrip("/")

    labelled = [(u, "phishing") for u in read_list(args.phish_file)]
    if args.phish_openphish:
        labelled += [(u, "phishing") for u in openphish_sample(args.phish_openphish, args.seed)]
    labelled += [(u, "legitimate") for u in read_list(args.safe_file)]
    if args.safe_builtin:
        labelled += [(u, "legitimate") for u in SAFE_BUILTIN]
    if not labelled:
        ap.error("give at least one of --phish-file, --phish-openphish, --safe-file, --safe-builtin")
    print(f"Evaluating {sum(l == 'phishing' for _, l in labelled)} phishing and "
          f"{sum(l == 'legitimate' for _, l in labelled)} legitimate links")

    # 1. Submit, one link per check.
    rows: list[dict] = []
    t0 = time.time()
    for i, (url, label) in enumerate(labelled):
        time.sleep(max(0.0, t0 + i / args.rate - time.time()))
        row = {"url": url, "label": label, "id": None, "status": "submit_failed", "level": None}
        try:
            checks = call("POST", f"{base}/api/checks", {"text": url}, args.token)["checks"]
            if checks and checks[0].get("url"):
                row.update(id=checks[0]["id"], status="queued")
            else:
                row["status"] = "not_a_link"
        except Exception as e:  # noqa: BLE001
            row["error"] = repr(e)[:120]
        rows.append(row)

    # 2. Wait for the verdicts.
    deadline = time.time() + args.timeout
    pending = [r for r in rows if r["id"]]
    while pending and time.time() < deadline:
        with cf.ThreadPoolExecutor(max_workers=16) as pool:
            views = list(pool.map(lambda r: _view(base, r["id"]), pending))
        for r, v in zip(pending, views):
            if v and v["status"] in ("done", "timed_out"):
                ev = v.get("evidence") or {}
                r.update(status=v["status"], level=(v.get("verdict") or {}).get("level"),
                         feed_match=bool(ev.get("feed_match")), loaded=_loaded(v),
                         brand=ev.get("brand"), seconds=v.get("seconds_to_verdict"))
        pending = [r for r in rows if r["status"] == "queued"]
        if pending:
            print(f"  {len(rows) - len(pending)}/{len(rows)} done")
            time.sleep(5)

    # 3. Score: only links whose page actually loaded.
    scored = [r for r in rows if r["status"] == "done" and r.get("loaded")]
    tp = [r for r in scored if r["label"] == "phishing" and r["level"] in FLAGGED]
    fn = [r for r in scored if r["label"] == "phishing" and r["level"] not in FLAGGED]
    fp = [r for r in scored if r["label"] == "legitimate" and r["level"] in FLAGGED]
    tn = [r for r in scored if r["label"] == "legitimate" and r["level"] not in FLAGGED]
    tp_own = [r for r in tp if not r.get("feed_match")]
    phish_scored = len(tp) + len(fn)
    phish_no_feed = len(tp_own) + len([r for r in fn if not r.get("feed_match")])

    def pct(a: int, b: int) -> float | None:
        return round(100 * a / b, 1) if b else None

    summary = {
        "submitted": len(rows),
        "scored": len(scored),
        "not_loaded_or_unfinished": len(rows) - len(scored),
        "confusion": {"true_positive": len(tp), "false_negative": len(fn),
                      "false_positive": len(fp), "true_negative": len(tn)},
        "precision_pct": pct(len(tp), len(tp) + len(fp)),
        "recall_pct": pct(len(tp), phish_scored),
        "recall_without_feed_pct": pct(len(tp_own), phish_no_feed) if phish_no_feed else None,
        "flagged_by_rules_or_model_alone": len(tp_own),
        "false_positive_rate_pct": pct(len(fp), len(fp) + len(tn)),
        "misses": [r["url"] for r in fn],
        "false_alarms": [r["url"] for r in fp],
    }

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with open(out / f"accuracy-{stamp}.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["url", "label", "id", "status", "level", "loaded",
                                           "feed_match", "brand", "seconds", "error"], extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    (out / f"accuracy-{stamp}-summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k not in ("misses", "false_alarms")}, indent=2))
    print(f"Wrote {out}/accuracy-{stamp}.csv and -summary.json")


def _view(base: str, check_id: str) -> dict | None:
    try:
        return call("GET", f"{base}/api/checks/{check_id}")
    except Exception:  # noqa: BLE001
        return None


def _loaded(view: dict) -> bool:
    """Did the sandbox reach a page? Dead phishing links can't be judged fairly."""
    ev = view.get("evidence") or {}
    if view.get("status") != "done":
        return False
    return not ev.get("load_error") or bool(ev.get("screenshot_key"))


if __name__ == "__main__":
    main()
