"""Verdict worker: evidence in, plain-English verdict out.

Reads the verdict queue (fed by the sandbox, or directly by the API for a
message without a link), then:
  1. looks up facts the page can't fake (domain age, phishing feed);
  2. scores the evidence with fixed rules (rules.py);
  3. asks the AI for a clearer explanation (ai.py), if enabled;
  4. merges the two: the final level is the MORE severe of the rules' and
     the AI's, so the AI can warn more but never less;
  5. writes the result to the database and caches it for 24 hours by URL.

Idempotency: the queue delivers "at least once", so the same message can arrive
twice. The final write is conditional on the check not being done yet; a
duplicate does no harm and is simply deleted.
"""
from __future__ import annotations

import os
import signal
import time
from pathlib import Path

from scamshield_common import cloud, obs

from . import ai, rules

CACHE_HOURS = float(os.environ.get("CACHE_HOURS", "24"))
HEARTBEAT = Path(os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat"))
# Approximate compute price of one second of each worker task, for the cost
# metric (Fargate price x task size; see docs/report.md, "Cost").
SANDBOX_USD_PER_S = float(os.environ.get("SANDBOX_USD_PER_S", "0.0000041"))
VERDICT_USD_PER_S = float(os.environ.get("VERDICT_USD_PER_S", "0.0000034"))
FIXED_USD_PER_CHECK = 0.000006  # ~4 SQS requests + ~4 DynamoDB writes + 1 S3 PUT

store = cloud.store()
queues = cloud.queues()
table = getattr(store, "table", None)  # the raw DynamoDB table (AWS only; used by tests)
_stopping = False


def _stop(signum, _frame):
    global _stopping
    _stopping = True


def process(body: dict) -> str:
    """Judge one check. Returns what happened: done | duplicate | missing."""
    t0 = time.monotonic()
    check_id = body["check_id"]
    signals = body.get("signals")
    item = store.get(check_id)
    if not item:
        return "missing"  # expired or deleted; nothing to do
    if item.get("status") == "done":
        return "duplicate"
    obs.annotate("check_id", check_id)
    # lets the result page show "weighing the evidence"
    if not store.update(check_id, {"stage": "judging"}, unless_done=True):
        return "duplicate"

    url = item.get("url")
    with obs.subsegment("rules"):
        result = rules.evaluate(url, item.get("message_text", ""), signals)

    prompt = ai.build_prompt(url, item.get("message_text", ""), signals, result.level, result.reasons(), result.facts)
    ai_result = ai.judge(prompt)
    rule_verdict = rules.template(result, no_link=url is None)

    final_level = result.level
    verdict = rule_verdict
    decided_by = "rules"
    if ai_result.verdict:
        final_level = rules.more_severe(result.level, ai_result.verdict["level"])
        if ai_result.verdict["level"] == final_level:
            verdict, decided_by = ai_result.verdict, ("rules+ai" if final_level == result.level else "ai")
        else:  # the AI was less worried than the rules: keep the rules' wording
            decided_by = "rules (ai overruled)"
    verdict = {**verdict, "level": final_level, "decided_by": decided_by, "reasons": result.reasons()}

    verdict_s = time.monotonic() - t0
    detonation_s = float((signals or {}).get("seconds") or 0)
    total_s = round(time.time() - float(item["created_at"]), 2)
    cost = FIXED_USD_PER_CHECK + detonation_s * SANDBOX_USD_PER_S + verdict_s * VERDICT_USD_PER_S + ai_result.cost_usd

    update = {
        "status": "done",
        "verdict": verdict,
        "evidence": result.facts,
        "timings": {"detonation_s": round(detonation_s, 2), "verdict_s": round(verdict_s, 2), "total_s": total_s},
        "cost_usd": round(cost, 6),
        "ai": {"outcome": ai_result.outcome, "model": ai.MODEL if ai.PROVIDER != "none" else None,
               "input_tokens": ai_result.input_tokens, "output_tokens": ai_result.output_tokens},
        "finished_at": time.time(),
    }
    if not store.update(check_id, update, unless_done=True):
        return "duplicate"  # another worker finished it first

    if url and item.get("url_hash") and final_level != "unknown":
        store.put({
            "id": f"url#{item['url_hash']}", "kind": "cache", "check_id": check_id,
            "expires_at": time.time() + CACHE_HOURS * 3600,
            "ttl": int(time.time() + CACHE_HOURS * 3600 + 86400),
        })

    obs.metric("Verdicts", 1, Level=final_level)
    obs.metric("TimeToVerdictSeconds", total_s, "Seconds")
    obs.metric("VerdictSeconds", round(verdict_s, 3), "Seconds")
    obs.metric("EstimatedCostUSD", cost, "None")
    obs.metric("AICalls", 1, Outcome=ai_result.outcome)
    obs.log("verdict", check_id=check_id, verdict_level=final_level, rule_level=result.level, score=result.score,
            decided_by=decided_by, ai=ai_result.outcome, total_s=total_s, cost_usd=round(cost, 6))
    return "done"


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    obs.log("starting", queue="verdict", cloud=cloud.CLOUD, ai=ai.PROVIDER, model=ai.MODEL)
    while not _stopping:
        HEARTBEAT.touch()
        messages = _receive()
        for message in messages:
            try:
                with obs.segment("verdict", message.trace):
                    outcome = process(message.body)
            except Exception as e:  # leave it on the queue: retried, then dead-lettered
                obs.log("verdict_failed", level="error", error=repr(e)[:300])
                obs.metric("VerdictFailures", 1)
                continue
            if outcome != "done":
                obs.log("skipped", outcome=outcome)
            try:
                queues.delete("verdict", message)
            except cloud.CloudError as e:  # it will come back and be skipped as a duplicate
                obs.log("delete_failed", level="warning", error=str(e)[:200])
    obs.log("stopped")


def _receive() -> list:
    """Next messages, or [] after a short pause (empty queue or a cloud error)."""
    try:
        messages = queues.receive("verdict", max_messages=5, visibility_s=60)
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
