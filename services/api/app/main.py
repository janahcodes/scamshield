"""ScamShield API: takes a suspicious message, queues the checks, serves results.

POST /api/checks          paste a message -> one check per link (max 3), queued
GET  /api/checks/{id}     status, verdict and evidence for one check
GET  /api/checks/{id}/screenshot   the sandbox's screenshot (proxied from S3)
GET  /api/recent          latest finished checks, for the presentation "wall"
GET  /api/stats           queue depths, so the wall can show the backlog live
GET  /healthz, /readyz    liveness (process up) and readiness (DynamoDB reachable)

The API never opens a submitted link itself. It only writes a DynamoDB item
and an SQS message; the isolated sandbox workers do the dangerous part.
"""
from __future__ import annotations

import collections
import json
import os
import threading
import time
import uuid
from pathlib import Path

import segno
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scamshield_common import aws, obs
from scamshield_common.urls import extract_urls, redact, url_hash

TABLE_NAME = os.environ["TABLE_NAME"]
SCREENSHOT_BUCKET = os.environ["SCREENSHOT_BUCKET"]
DETONATE_QUEUE_URL = os.environ["DETONATE_QUEUE_URL"]
VERDICT_QUEUE_URL = os.environ["VERDICT_QUEUE_URL"]
DLQ_URLS = [u for u in os.environ.get("DLQ_URLS", "").split(",") if u]
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
LOADTEST_TOKEN = os.environ.get("LOADTEST_TOKEN", "")
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "20"))
MAX_LINKS = int(os.environ.get("MAX_LINKS", "3"))
CACHE_HOURS = float(os.environ.get("CACHE_HOURS", "24"))
CHECK_TIMEOUT_S = int(os.environ.get("CHECK_TIMEOUT_S", "300"))
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "7"))
DEMO_BASE_URL = os.environ.get("DEMO_BASE_URL", "").rstrip("/")  # fictional test pages, for the sample buttons
ECS_CLUSTER = os.environ.get("ECS_CLUSTER", "")  # set in AWS: the wall shows how many browsers are running

STATIC = Path(__file__).parent / "static"

table = aws.table(TABLE_NAME)
sqs = aws.client("sqs")
s3 = aws.client("s3")
ecs = aws.client("ecs") if ECS_CLUSTER else None

app = FastAPI(title="ScamShield", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class SubmitIn(BaseModel):
    text: str = Field(..., max_length=4000)


# ------------------------------------------------------------ rate limiting
# A per-task, per-IP sliding window. Good enough to stop one person flooding
# the demo; a real deployment would use AWS WAF rate-based rules at the ALB.
_hits: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_hits_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")  # set by the load balancer
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "?")


def _rate_limited(ip: str) -> bool:
    now = time.time()
    with _hits_lock:
        q = _hits[ip]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= RATE_LIMIT_PER_MIN:
            return True
        q.append(now)
        return False


@app.middleware("http")
async def access_log(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        ms = (time.perf_counter() - t0) * 1000
        obs.log("http", method=request.method, path=path, status=response.status_code, ms=round(ms, 1))
    return response


# ------------------------------------------------------------------- pages
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/c/{check_id}")
def case_page(check_id: str):
    """Shareable report for one check (the page loads the data itself)."""
    return FileResponse(STATIC / "case.html")


@app.get("/wall")
def wall():
    return FileResponse(STATIC / "wall.html")


@app.get("/qr.svg")
def qr():
    svg = segno.make(PUBLIC_URL, error="m").svg_inline(scale=8, dark="#111", light="#fff")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz():
    try:
        table.meta.client.describe_table(TableName=TABLE_NAME)
    except (BotoCoreError, ClientError) as e:
        obs.log("not_ready", level="warning", error=str(e))
        raise HTTPException(503, "database unreachable")
    return {"ok": True}


# -------------------------------------------------------------------- API
@app.post("/api/checks", status_code=202)
def submit(body: SubmitIn, request: Request):
    loadtest = bool(LOADTEST_TOKEN) and request.headers.get("x-load-test-token") == LOADTEST_TOKEN
    if not loadtest and _rate_limited(_client_ip(request)):
        obs.metric("RateLimited", 1)
        raise HTTPException(429, "Too many checks from this connection. Please wait a minute.")

    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Paste the message or link you want checked.")

    with obs.segment("api.submit"):
        urls = extract_urls(text, limit=MAX_LINKS)
        stored_text = redact(text)[:2000]
        submission_id = uuid.uuid4().hex[:12]
        source = "loadtest" if loadtest else "web"
        out = []
        try:
            if not urls:  # no link: judge the wording alone, no sandbox needed
                check = _new_check(submission_id, None, stored_text, source)
                _enqueue(VERDICT_QUEUE_URL, {"check_id": check["id"], "signals": None})
                out.append({"id": check["id"], "url": None, "cached": False})
            for url in urls:
                cached = _cached_check(url_hash(url))
                if cached:
                    obs.metric("CacheHits", 1)
                    out.append({"id": cached, "url": url, "cached": True})
                    continue
                check = _new_check(submission_id, url, stored_text, source)
                _enqueue(DETONATE_QUEUE_URL, {"check_id": check["id"], "url": url})
                out.append({"id": check["id"], "url": url, "cached": False})
        except (BotoCoreError, ClientError) as e:
            obs.log("submit_failed", level="error", error=str(e))
            raise HTTPException(503, "We couldn't queue your check. Please try again.")

    obs.metric("ChecksSubmitted", len(out), Source=source)
    obs.log("submitted", submission_id=submission_id, links=len(urls), source=source)
    return {"submission_id": submission_id, "checks": out}


@app.get("/api/checks/{check_id}")
def get_check(check_id: str):
    item = _get(check_id)
    return _public_view(item)


@app.get("/api/checks/{check_id}/screenshot")
def screenshot(check_id: str):
    item = _get(check_id)
    key = (item.get("evidence") or {}).get("screenshot_key")
    if not key:
        raise HTTPException(404, "No screenshot for this check")
    try:
        obj = s3.get_object(Bucket=SCREENSHOT_BUCKET, Key=key)
    except ClientError:
        raise HTTPException(404, "Screenshot expired")
    return Response(obj["Body"].read(), media_type=obj.get("ContentType", "image/jpeg"),
                    headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/recent")
def recent(limit: int = 20, include_loadtest: bool = False):
    limit = max(1, min(limit, 50))
    resp = table.query(
        IndexName="recent",
        KeyConditionExpression=Key("kind").eq("check"),
        ScanIndexForward=False,  # newest first
        Limit=limit * 4,
    )
    items = [aws.from_dynamo(i) for i in resp["Items"]]
    items = [i for i in items if i.get("status") == "done" and (include_loadtest or i.get("source") != "loadtest")]
    return {"checks": [_public_view(i, brief=True) for i in items[:limit]]}


@app.get("/api/config")
def config():
    """Sample messages for the "try an example" buttons (fictional demo pages)."""
    if not DEMO_BASE_URL:
        return {"samples": []}
    d = DEMO_BASE_URL
    return {"samples": [
        {"label": "Parcel fee text", "text": f"ParcelPoint: your package is on hold due to an unpaid $1.99 redelivery fee. Pay within 24 hours: {d}/go.html"},
        {"label": "Account locked", "text": f"ParcelPoint security: unusual activity was detected. Verify your account now to avoid suspension {d}/signin.html"},
        {"label": "Recipe from a friend", "text": f"Here's that lemon cake recipe I told you about! {d}/recipes.html"},
    ]}


def _browsers() -> dict | None:
    if not ecs:
        return None
    try:
        svc = ecs.describe_services(cluster=ECS_CLUSTER, services=["sandbox"])["services"][0]
        return {"running": svc["runningCount"], "desired": svc["desiredCount"]}
    except (BotoCoreError, ClientError, IndexError, KeyError):
        return None


@app.get("/api/stats")
def stats():
    def depth(url: str) -> dict:
        a = sqs.get_queue_attributes(
            QueueUrl=url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        return {"waiting": int(a.get("ApproximateNumberOfMessages", 0)),
                "in_progress": int(a.get("ApproximateNumberOfMessagesNotVisible", 0))}
    try:
        return {
            "detonate": depth(DETONATE_QUEUE_URL),
            "verdict": depth(VERDICT_QUEUE_URL),
            "dead_letter": sum(depth(u)["waiting"] for u in DLQ_URLS),
            "browsers": _browsers(),
        }
    except (BotoCoreError, ClientError) as e:
        return JSONResponse({"error": str(e)}, status_code=503)


# ---------------------------------------------------------------- helpers
def _new_check(submission_id: str, url: str | None, text: str, source: str) -> dict:
    now = time.time()
    item = {
        "id": uuid.uuid4().hex,
        "kind": "check",           # partition key of the "recent" index
        "submission_id": submission_id,
        "url": url,
        "url_hash": url_hash(url) if url else None,
        "message_text": text,
        "status": "queued",
        "source": source,
        "created_at": now,
        "ttl": int(now + KEEP_DAYS * 86400),  # DynamoDB deletes old checks for free
    }
    table.put_item(Item=aws.to_dynamo(item))
    obs.annotate("check_id", item["id"])
    return item


def _enqueue(queue_url: str, body: dict) -> None:
    with obs.subsegment("enqueue"):
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(body),
                         MessageAttributes=aws.message_attrs(obs.trace_header()))


def _cached_check(h: str) -> str | None:
    """A finished check of the same link in the last CACHE_HOURS, if any."""
    item = table.get_item(Key={"id": f"url#{h}"}).get("Item")
    if item and float(item.get("expires_at", 0)) > time.time():
        return item["check_id"]
    return None


def _get(check_id: str) -> dict:
    if not check_id.isalnum() or len(check_id) > 64:
        raise HTTPException(404, "Not found")
    item = table.get_item(Key={"id": check_id}).get("Item")
    if not item or item.get("kind") != "check":
        raise HTTPException(404, "Not found")
    return aws.from_dynamo(item)


def _public_view(item: dict, brief: bool = False) -> dict:
    status = item.get("status")
    age = time.time() - float(item.get("created_at", 0))
    if status == "queued" and age > CHECK_TIMEOUT_S:
        status = "timed_out"
    view = {
        "id": item["id"],
        "url": item.get("url"),
        "status": status,
        "stage": item.get("stage") if status == "queued" else None,
        "created_at": item.get("created_at"),
        "verdict": item.get("verdict"),
        "seconds_to_verdict": (item.get("timings") or {}).get("total_s"),
    }
    if not brief:
        view["evidence"] = item.get("evidence")
        view["has_screenshot"] = bool((item.get("evidence") or {}).get("screenshot_key"))
    return view
