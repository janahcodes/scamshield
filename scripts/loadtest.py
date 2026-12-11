#!/usr/bin/env python3
"""Load test: submit N links as fast as allowed and measure how long verdicts take.

    python scripts/loadtest.py --base http://<alb> --target http://<demo-site>/track.html \
        --count 500 --rate 20 --token "$(aws secretsmanager get-secret-value ...)"

Every link gets a unique ?n= so the 24-hour cache can't answer it; each one
really goes through a sandbox browser. While it runs, watch the dashboard:
the detonate queue grows, autoscaling adds sandbox tasks, the queue drains.
Writes a CSV of every check plus a summary to evidence/.
Standard library only, so it runs anywhere with Python 3.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import statistics
import time
import urllib.request
from pathlib import Path


def call(method: str, url: str, body: dict | None = None, token: str = "") -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json"})
    if token:
        req.add_header("x-load-test-token", token)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="ScamShield URL, e.g. http://my-alb.us-east-2.elb.amazonaws.com")
    ap.add_argument("--target", required=True, help="a demo page to check, e.g. http://<demo-bucket>/track.html")
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--rate", type=float, default=20, help="submissions per second")
    ap.add_argument("--token", default="", help="load-test token (skips the per-IP rate limit)")
    ap.add_argument("--timeout", type=int, default=600, help="seconds to wait for all verdicts")
    ap.add_argument("--out", default="evidence")
    args = ap.parse_args()
    base = args.base.rstrip("/")

    # 1. Submit at a steady rate.
    submitted: dict[str, float] = {}
    errors = 0
    t_start = time.time()
    with cf.ThreadPoolExecutor(max_workers=32) as pool:
        futures = []
        for i in range(args.count):
            when = t_start + i / args.rate
            time.sleep(max(0.0, when - time.time()))
            futures.append(pool.submit(call, "POST", f"{base}/api/checks",
                                       {"text": f"Load test {i}: {args.target}?n={i}-{int(t_start)}"}, args.token))
        for f in futures:
            try:
                for c in f.result()["checks"]:
                    submitted[c["id"]] = time.time()
            except Exception as e:  # noqa: BLE001
                errors += 1
                print("submit failed:", e)
    print(f"submitted {len(submitted)} checks in {time.time() - t_start:.1f}s ({errors} errors)")

    # 2. Poll until every check is done (or the timeout).
    results: dict[str, dict] = {}
    deadline = time.time() + args.timeout
    pending = set(submitted)
    while pending and time.time() < deadline:
        with cf.ThreadPoolExecutor(max_workers=16) as pool:
            for cid, view in zip(list(pending), pool.map(lambda c: _safe_get(base, c), list(pending))):
                if view and view["status"] in ("done", "timed_out"):
                    results[cid] = view
                    pending.discard(cid)
        print(f"  {len(results)}/{len(submitted)} done, {len(pending)} pending, t+{time.time() - t_start:.0f}s")
        if pending:
            time.sleep(5)

    # 3. Report.
    times = sorted(v["seconds_to_verdict"] for v in results.values() if v.get("seconds_to_verdict"))
    levels: dict[str, int] = {}
    for v in results.values():
        lvl = (v.get("verdict") or {}).get("level", v["status"])
        levels[lvl] = levels.get(lvl, 0) + 1
    pct = lambda p: times[min(len(times) - 1, int(p / 100 * len(times)))] if times else None  # noqa: E731
    summary = {
        "submitted": len(submitted), "submit_errors": errors, "completed": len(results), "unfinished": len(pending),
        "rate_per_s": args.rate, "levels": levels,
        "seconds_to_verdict": {"p50": pct(50), "p90": pct(90), "p99": pct(99), "max": times[-1] if times else None,
                               "mean": round(statistics.mean(times), 2) if times else None},
        "wall_clock_s": round(time.time() - t_start, 1),
    }
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with open(out / f"loadtest-{stamp}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["check_id", "status", "level", "seconds_to_verdict"])
        for cid in submitted:
            v = results.get(cid, {})
            w.writerow([cid, v.get("status", "pending"), (v.get("verdict") or {}).get("level"), v.get("seconds_to_verdict")])
    (out / f"loadtest-{stamp}-summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


def _safe_get(base: str, cid: str) -> dict | None:
    try:
        return call("GET", f"{base}/api/checks/{cid}")
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    main()
