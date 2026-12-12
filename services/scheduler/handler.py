"""Scheduled jobs, run as one AWS Lambda function triggered by EventBridge.

Two schedules invoke it, each passing the job to run:

  {"job": "insights"}  every 5 minutes: summarise the last week of checks
                       into one DynamoDB item for the trends page.
  {"job": "feed"}      every hour: download the OpenPhish list of known
                       phishing links once and save it to S3, where every
                       verdict worker reads it. Before this, each worker
                       task downloaded the feed itself.

Short, periodic, bursty work like this is what functions-as-a-service is for:
it costs nothing between runs, and there is no container sitting idle.
"""
from __future__ import annotations

import os
import urllib.request

from scamshield_common import aws, insights, obs

TABLE_NAME = os.environ["TABLE_NAME"]
FEED_BUCKET = os.environ.get("FEED_BUCKET", "")
FEED_KEY = os.environ.get("FEED_KEY", "feeds/openphish.txt")
FEED_URL = os.environ.get("FEED_URL", "https://openphish.com/feed.txt")
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "7"))
MAX_FEED_BYTES = 20 * 1024 * 1024


def run_insights() -> dict:
    table = aws.table(TABLE_NAME)
    data = insights.compute(table, KEEP_DAYS)
    insights.save(table, data)
    obs.log("insights_saved", total=data["total"])
    return {"total": data["total"]}


def run_feed() -> dict:
    if not FEED_BUCKET:
        return {"skipped": "no FEED_BUCKET"}
    with urllib.request.urlopen(FEED_URL, timeout=20) as r:
        body = r.read(MAX_FEED_BYTES)
    lines = [ln for ln in body.decode("utf-8", "ignore").splitlines() if ln.startswith("http")]
    if not lines:  # keep yesterday's list rather than replacing it with nothing
        raise RuntimeError("feed download had no links")
    aws.client("s3").put_object(Bucket=FEED_BUCKET, Key=FEED_KEY, Body="\n".join(lines).encode(),
                                ContentType="text/plain")
    obs.log("feed_saved", links=len(lines))
    obs.metric("FeedLinks", len(lines))
    return {"links": len(lines)}


JOBS = {"insights": run_insights, "feed": run_feed}


def handler(event, context=None):
    job = (event or {}).get("job", "insights")
    if job not in JOBS:
        raise ValueError(f"unknown job {job!r}")
    return JOBS[job]()
