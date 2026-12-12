"""Sandbox worker: takes links off the detonate queue and opens them safely.

One task runs one browser and opens one link at a time. To check more links
at once we run more tasks: ECS autoscaling adds tasks when the queue's
backlog per task grows (infra/live/autoscaling.tf).

Reliability:
  - A message is deleted only after its result is safely on the verdict
    queue. If the task dies mid-check (crash, scale-in, Fargate Spot
    reclaiming the machine), SQS makes the message visible again after the
    visibility timeout and another task picks it up.
  - After 3 failed attempts SQS moves the message to the dead-letter queue,
    which raises a CloudWatch alarm instead of retrying forever.
  - On SIGTERM (ECS stopping the task) the current check is finished, then
    the loop exits. ECS waits up to stopTimeout (60 s) before forcing it.

Permissions (infra/live/iam.tf): receive/delete on the detonate queue, send
to the verdict queue, and put objects under screenshots/ in one bucket.
Nothing else, so a compromised browser has nothing useful to reach.
"""
from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from scamshield_common import aws, obs

from .detonate import detonate

DETONATE_QUEUE_URL = os.environ["DETONATE_QUEUE_URL"]
VERDICT_QUEUE_URL = os.environ["VERDICT_QUEUE_URL"]
SCREENSHOT_BUCKET = os.environ["SCREENSHOT_BUCKET"]
DEVICE = os.environ.get("BROWSER_DEVICE", "iPhone 13")
RESTART_BROWSER_EVERY = int(os.environ.get("RESTART_BROWSER_EVERY", "50"))
HEARTBEAT = Path(os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat"))

sqs = aws.client("sqs")
s3 = aws.client("s3")

_stopping = False


def _stop(signum, _frame):
    global _stopping
    _stopping = True
    obs.log("stopping", signal=signum)


def handle(browser, device: dict, message: dict) -> None:
    body = json.loads(message["Body"])
    check_id, url = body["check_id"], body["url"]
    receive_count = int(message.get("Attributes", {}).get("ApproximateReceiveCount", 1))

    with obs.segment("sandbox", aws.trace_from(message)):
        obs.annotate("check_id", check_id)
        with obs.subsegment("browser"):
            result = detonate(browser, url, device)

        screenshot_key = None
        if result.screenshot:
            screenshot_key = f"screenshots/{check_id}.jpg"
            with obs.subsegment("upload_screenshot"):
                s3.put_object(Bucket=SCREENSHOT_BUCKET, Key=screenshot_key, Body=result.screenshot,
                              ContentType="image/jpeg")

        signals = result.signals()
        signals["screenshot_key"] = screenshot_key
        with obs.subsegment("enqueue_verdict"):
            sqs.send_message(
                QueueUrl=VERDICT_QUEUE_URL,
                MessageBody=json.dumps({"check_id": check_id, "signals": signals}),
                MessageAttributes=aws.message_attrs(obs.trace_header()),
            )

    outcome = "blocked" if (result.load_error or "").startswith("blocked") else ("error" if result.load_error else "ok")
    obs.metric("DetonationSeconds", result.seconds, "Seconds")
    obs.metric("Detonations", 1, Outcome=outcome)
    if result.blocked_requests:
        obs.metric("BlockedRequests", len(result.blocked_requests))
    obs.log("detonated", check_id=check_id, outcome=outcome, seconds=result.seconds,
            redirects=max(0, len(result.redirect_chain) - 1), final_url=result.final_url,
            blocked=len(result.blocked_requests), attempt=receive_count)


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    obs.log("starting", queue=DETONATE_QUEUE_URL)

    with sync_playwright() as pw:
        device = dict(pw.devices[DEVICE])
        device.pop("default_browser_type", None)
        browser, used = None, 0
        while not _stopping:
            HEARTBEAT.touch()  # the container health check watches this file
            if browser is None or not browser.is_connected() or used >= RESTART_BROWSER_EVERY:
                if browser is not None:
                    browser.close()
                # Fresh Chromium every N links keeps memory flat. Playwright
                # runs Chromium with --no-sandbox; the isolation boundary is
                # the Fargate task itself (its own micro-VM), see the report.
                browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
                used = 0

            messages = aws.receive(
                sqs,
                QueueUrl=DETONATE_QUEUE_URL,
                MaxNumberOfMessages=1,      # one browser, one link at a time
                WaitTimeSeconds=20,         # long polling: no busy loop, fewer API calls
                MessageAttributeNames=["All"],
                AttributeNames=["ApproximateReceiveCount", "SentTimestamp"],
            )
            for message in messages:
                try:
                    handle(browser, device, message)
                except Exception as e:  # leave the message: SQS retries, then dead-letters it
                    obs.log("detonation_failed", level="error", error=repr(e)[:300])
                    obs.metric("DetonationFailures", 1)
                    continue
                sqs.delete_message(QueueUrl=DETONATE_QUEUE_URL, ReceiptHandle=message["ReceiptHandle"])
                used += 1
                queued_s = time.time() - int(message["Attributes"]["SentTimestamp"]) / 1000
                obs.metric("QueueWaitSeconds", round(queued_s, 2), "Seconds")
        if browser is not None:
            browser.close()
    obs.log("stopped")


if __name__ == "__main__":
    main()
