"""Sandbox worker: takes links off the detonate queue and opens them safely.

One task runs one browser and opens one link at a time. To check more links
at once we run more tasks: ECS autoscaling (AWS) or KEDA (Azure Container
Apps) adds tasks when the queue's backlog per task grows.

Reliability:
  - A message is deleted only after its result is safely on the verdict
    queue. If the task dies mid-check (crash, scale-in, Fargate Spot
    reclaiming the machine), SQS makes the message visible again after the
    visibility timeout and another task picks it up.
  - After 3 failed attempts the message moves to the dead-letter queue
    (SQS redrive, or '<queue>-poison' on Azure), which raises an alarm
    instead of retrying forever.
  - On SIGTERM (ECS stopping the task) the current check is finished, then
    the loop exits. ECS waits up to stopTimeout (60 s) before forcing it.

Permissions (infra/live/iam.tf): receive/delete on the detonate queue, send
to the verdict queue, and put objects under screenshots/ in one bucket.
Nothing else, so a compromised browser has nothing useful to reach.
"""
from __future__ import annotations

import os
import signal
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from scamshield_common import cloud, obs

from .detonate import detonate

DEVICE = os.environ.get("BROWSER_DEVICE", "iPhone 13")
RESTART_BROWSER_EVERY = int(os.environ.get("RESTART_BROWSER_EVERY", "50"))
HEARTBEAT = Path(os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat"))

queues = cloud.queues()
blobs = cloud.blobs()

_stopping = False


def _stop(signum, _frame):
    global _stopping
    _stopping = True
    obs.log("stopping", signal=signum)


def handle(browser, device: dict, message: cloud.Message) -> None:
    check_id, url = message.body["check_id"], message.body["url"]
    receive_count = message.receive_count

    with obs.segment("sandbox", message.trace):
        obs.annotate("check_id", check_id)
        with obs.subsegment("browser"):
            result = detonate(browser, url, device)

        screenshot_key = None
        if result.screenshot:
            screenshot_key = f"screenshots/{check_id}.jpg"
            with obs.subsegment("upload_screenshot"):
                blobs.put(screenshot_key, result.screenshot, "image/jpeg")

        signals = result.signals()
        signals["screenshot_key"] = screenshot_key
        with obs.subsegment("enqueue_verdict"):
            queues.send("verdict", {"check_id": check_id, "signals": signals}, obs.trace_header())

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
    obs.log("starting", queue="detonate", cloud=cloud.CLOUD)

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

            messages = _receive()  # one browser, one link at a time
            for message in messages:
                try:
                    handle(browser, device, message)
                except Exception as e:  # leave the message: SQS retries, then dead-letters it
                    obs.log("detonation_failed", level="error", error=repr(e)[:300])
                    obs.metric("DetonationFailures", 1)
                    continue
                try:
                    queues.delete("detonate", message)
                except cloud.CloudError as e:  # redelivered later; the verdict worker skips duplicates
                    obs.log("delete_failed", level="warning", error=str(e)[:200])
                used += 1
                queued_s = time.time() - message.sent_at
                obs.metric("QueueWaitSeconds", round(queued_s, 2), "Seconds")
        if browser is not None:
            browser.close()
    obs.log("stopped")


def _receive() -> list:
    """The next link, or [] after a short pause (empty queue or a cloud error)."""
    try:
        # Visibility: longer than the slowest page load plus upload, so a
        # link isn't handed to a second browser while the first still works on it.
        messages = queues.receive("detonate", max_messages=1, visibility_s=120)
    except cloud.CloudError as e:
        obs.log("receive_failed", level="warning", error=str(e)[:200])
        obs.metric("ReceiveErrors", 1)
        time.sleep(5)
        return []
    if not messages and cloud.CLOUD == "azure":
        time.sleep(1)  # Storage Queues have no long polling; SQS waits up to 20 s itself
    return messages


if __name__ == "__main__":
    main()
