"""Scheduled jobs.

AWS:   one Lambda function, invoked by EventBridge Scheduler with {"job": ...}.
Azure: Container Apps jobs on a cron schedule: python handler.py <job>

  insights  every 5 minutes: summarise the last week of checks into one
            record for the trends page. On Azure it also deletes checks
            older than KEEP_DAYS (Table Storage has no TTL).
  feed      every hour: download the OpenPhish list of known phishing links
            once and save it to object storage, where every verdict worker
            reads it. Before this, each worker task downloaded the feed itself.

Short, periodic, bursty work like this is what functions-as-a-service is for:
it costs nothing between runs, and there is no container sitting idle.
"""
from __future__ import annotations

import os
import sys
import time
import urllib.request

from scamshield_common import cloud, insights, obs

FEED_BUCKET = os.environ.get("FEED_BUCKET", "")
FEED_KEY = os.environ.get("FEED_KEY", "feeds/openphish.txt")
FEED_URL = os.environ.get("FEED_URL", "https://openphish.com/feed.txt")
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "7"))
MAX_FEED_BYTES = 20 * 1024 * 1024


def run_insights() -> dict:
    store = cloud.store()
    data = insights.compute(store, KEEP_DAYS)
    insights.save(store, data)
    purged = 0
    if hasattr(store, "delete_older_than"):
        purged = store.delete_older_than(time.time() - KEEP_DAYS * 86400)
    obs.log("insights_saved", total=data["total"], purged=purged)
    return {"total": data["total"]}


def run_feed() -> dict:
    if not FEED_BUCKET:
        return {"skipped": "no FEED_BUCKET"}
    with urllib.request.urlopen(FEED_URL, timeout=20) as r:
        body = r.read(MAX_FEED_BYTES)
    lines = [ln for ln in body.decode("utf-8", "ignore").splitlines() if ln.startswith("http")]
    if not lines:  # keep yesterday's list rather than replacing it with nothing
        raise RuntimeError("feed download had no links")
    cloud.blobs(FEED_BUCKET).put(FEED_KEY, "\n".join(lines).encode(), "text/plain")
    obs.log("feed_saved", links=len(lines))
    obs.metric("FeedLinks", len(lines))
    return {"links": len(lines)}


JOBS = {"insights": run_insights, "feed": run_feed}


def handler(event, context=None):
    job = (event or {}).get("job", "insights")
    if job not in JOBS:
        raise ValueError(f"unknown job {job!r}")
    return JOBS[job]()


if __name__ == "__main__":  # Azure Container Apps job: python handler.py <job>
    with obs.segment(f"scheduler.{sys.argv[1] if len(sys.argv) > 1 else 'insights'}"):
        print(handler({"job": sys.argv[1] if len(sys.argv) > 1 else "insights"}))
