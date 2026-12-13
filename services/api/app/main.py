"""ScamShield API: takes a suspicious message, queues the checks, serves results.

POST /api/checks          paste a message -> one check per link (max 3), queued
GET  /api/checks/{id}     status, verdict and evidence for one check
GET  /api/checks/{id}/screenshot   the sandbox's screenshot (proxied from S3)
GET  /api/recent          latest finished checks, for the presentation "wall"
GET  /api/stats           queue depths, so the wall can show the backlog live
POST /api/images          a screenshot or photo: QR codes and text are read, then checked
POST /api/links           a batch of links from the browser extension (links only, no text)
GET  /api/insights        what the service has seen recently: brands faked, levels, domains
GET  /healthz, /readyz    liveness (process up) and readiness (database reachable)

The API never opens a submitted link itself. It only writes a database record
and a queue message; the isolated sandbox workers do the dangerous part.
Storage, queues and files go through scamshield_common.cloud, so the same code
runs on AWS (DynamoDB, SQS, S3) or Azure (Table, Queue and Blob Storage).
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path

import segno
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scamshield_common import cloud, obs
from scamshield_common.cloud import CloudError
from scamshield_common import insights as summary
from scamshield_common.urls import extract_urls, redact, url_hash

from . import images

PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
LOADTEST_TOKEN = os.environ.get("LOADTEST_TOKEN", "")
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "20"))
LINKS_RATE_LIMIT_PER_MIN = int(os.environ.get("LINKS_RATE_LIMIT_PER_MIN", "60"))
MAX_BATCH = 20          # links per extension request
MAX_IMAGE_MB = 8
MAX_LINKS = int(os.environ.get("MAX_LINKS", "3"))
CACHE_HOURS = float(os.environ.get("CACHE_HOURS", "24"))
CHECK_TIMEOUT_S = int(os.environ.get("CHECK_TIMEOUT_S", "300"))
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "7"))
DEMO_BASE_URL = os.environ.get("DEMO_BASE_URL", "").rstrip("/")  # fictional test pages, for the sample buttons
SUMMARY_MAX_AGE_S = 900  # older than three missed scheduled runs: compute it here instead
ECS_CLUSTER = os.environ.get("ECS_CLUSTER", "")  # set in AWS: the wall shows how many browsers are running
SANDBOX_WAKE = os.environ.get("SANDBOX_WAKE", "0") == "1"  # scale to zero: start a browser when a link arrives
# Azure: the sandbox Container App's resource ID; the wall reads its replica count.
SANDBOX_APP_ID = os.environ.get("SANDBOX_APP_ID", "")

STATIC = Path(__file__).parent / "static"

store = cloud.store()
queues = cloud.queues()
blobs = cloud.blobs()
table = getattr(store, "table", None)  # the raw DynamoDB table (AWS only; used by tests)
if ECS_CLUSTER:
    from scamshield_common import aws
    ecs = aws.client("ecs")
else:
    ecs = None

app = FastAPI(title="ScamShield", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
obs.instrument_fastapi(app)


class SubmitIn(BaseModel):
    text: str = Field(..., max_length=4000)


class LinksIn(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=MAX_BATCH)


# ------------------------------------------------------------ rate limiting
# One counter per connection per minute, kept in the database so every API
# task shares it and a deploy doesn't reset it. The increment is atomic
# (DynamoDB ADD, or an ETag-checked write in Table Storage), so two tasks
# counting the same person at once can't both slip under the limit. The IP
# is stored hashed. If the database can't be reached we fall back to a per-task count in memory
# rather than turning every visitor away.
_hits: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_hits_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")  # set by the load balancer
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "?")


def _rate_limited(ip: str, bucket: str = "web", limit: int | None = None) -> bool:
    limit = limit or RATE_LIMIT_PER_MIN
    now = time.time()
    minute = int(now // 60)
    who = hashlib.sha256(f"{bucket}:{ip}".encode()).hexdigest()[:16]
    try:
        return store.incr(f"rate#{who}#{minute}", "hits", ttl=minute * 60 + 120) > limit
    except CloudError as e:
        obs.log("rate_limit_fallback", level="warning", error=str(e))
    with _hits_lock:
        q = _hits[f"{bucket}:{ip}"]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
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


@app.get("/insights")
def insights_page():
    return FileResponse(STATIC / "insights.html")


@app.get("/wall")
def wall():
    return FileResponse(STATIC / "wall.html")


@app.get("/qr.svg")
def qr():
    svg = segno.make(PUBLIC_URL, error="m").svg_inline(scale=8, dark="#111", light="#fff", omitsize=True)  # viewBox: scales to its box
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz():
    try:
        store.ping()
    except CloudError as e:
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
    return _submit_text(text, "loadtest" if loadtest else "web")


@app.post("/api/images", status_code=202)
async def submit_image(request: Request, file: UploadFile = File(...)):
    """A screenshot of a message, or a photo of a QR code."""
    if _rate_limited(_client_ip(request)):
        obs.metric("RateLimited", 1)
        raise HTTPException(429, "Too many checks from this connection. Please wait a minute.")
    data = await file.read(MAX_IMAGE_MB * 1024 * 1024 + 1)
    if len(data) > MAX_IMAGE_MB * 1024 * 1024:
        raise HTTPException(413, f"Images up to {MAX_IMAGE_MB} MB, please.")
    with obs.segment("api.image"):
        try:
            found = images.read(data)
        except images.BadImage as e:
            raise HTTPException(400, str(e))
    # QR links first: a QR code is a link the person can't read for themselves.
    text = "\n".join(found["qr"] + [found["text"]]).strip()
    if not text:
        raise HTTPException(422, "We couldn't find a QR code or any text in that picture. Try a sharper photo, or paste the message instead.")
    result = _submit_text(text, "image")
    result["found"] = {"qr_codes": len(found["qr"]), "text": found["text"][:600]}
    return result


@app.post("/api/links", status_code=202)
def submit_links(body: LinksIn, request: Request):
    """Links spotted by the browser extension in a chat or inbox.

    Only the links are sent, never the conversation. A link that was already
    checked in the last day returns its verdict straight away; one being
    checked right now returns the same check, so ten people seeing the same
    scam in a group chat cost one sandbox run."""
    if _rate_limited(_client_ip(request), "links", LINKS_RATE_LIMIT_PER_MIN):
        obs.metric("RateLimited", 1, Source="extension")
        raise HTTPException(429, "Too many links from this connection. Please wait a minute.")
    seen, out = set(), []
    with obs.segment("api.links"):
        try:
            for raw in body.urls:
                found = extract_urls(raw[:2000], limit=1)  # also rejects things that aren't links
                url = found[0] if found else None
                if not url or url in seen:
                    continue
                seen.add(url)
                h = url_hash(url)
                cached = _cached_check(h)
                if cached:
                    obs.metric("CacheHits", 1)
                    out.append({"url": url, "id": cached, "cached": True, **_brief(cached)})
                    continue
                pending = _inflight_check(h)
                if pending:
                    out.append({"url": url, "id": pending, "cached": False, "status": "queued"})
                    continue
                check = _new_check(uuid.uuid4().hex[:12], url, None, "extension")
                _mark_inflight(h, check["id"])
                _enqueue("detonate", {"check_id": check["id"], "url": url})
                out.append({"url": url, "id": check["id"], "cached": False, "status": "queued"})
        except CloudError as e:
            obs.log("links_failed", level="error", error=str(e))
            raise HTTPException(503, "We couldn't queue these links. Please try again.")
    obs.metric("ChecksSubmitted", sum(1 for c in out if not c["cached"]), Source="extension")
    return {"checks": out}


def _submit_text(text: str, source: str) -> dict:
    with obs.segment("api.submit"):
        urls = extract_urls(text, limit=MAX_LINKS)
        stored_text = redact(text)[:2000]
        submission_id = uuid.uuid4().hex[:12]
        out = []
        try:
            if not urls:  # no link: judge the wording alone, no sandbox needed
                check = _new_check(submission_id, None, stored_text, source)
                _enqueue("verdict", {"check_id": check["id"], "signals": None})
                out.append({"id": check["id"], "url": None, "cached": False})
            for url in urls:
                cached = _cached_check(url_hash(url))
                if cached:
                    obs.metric("CacheHits", 1)
                    out.append({"id": cached, "url": url, "cached": True})
                    continue
                check = _new_check(submission_id, url, stored_text, source)
                _enqueue("detonate", {"check_id": check["id"], "url": url})
                out.append({"id": check["id"], "url": url, "cached": False})
        except CloudError as e:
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
        found = blobs.get(key)
    except CloudError:
        found = None
    if not found:
        raise HTTPException(404, "Screenshot expired")
    return Response(found[0], media_type=found[1] or "image/jpeg",
                    headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/recent")
def recent(limit: int = 20, include_loadtest: bool = False):
    limit = max(1, min(limit, 50))
    items = store.recent_checks(since=time.time() - KEEP_DAYS * 86400, limit=limit * 4)  # newest first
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


_insights_cache: dict = {"at": 0.0, "data": None}


@app.get("/api/insights")
def insights():
    """The last week of finished checks, summarised.

    In the cloud a scheduled job (AWS Lambda or an Azure Container Apps job)
    writes this summary every five minutes, so a page view is one key lookup. Without a fresh summary (local
    development) the API computes it itself. Either way, cached for 30 s."""
    if _insights_cache["data"] and time.time() - _insights_cache["at"] < 30:
        return _insights_cache["data"]
    data = summary.load(store, max_age_s=SUMMARY_MAX_AGE_S) or summary.compute(store, KEEP_DAYS)
    _insights_cache.update(at=time.time(), data=data)
    return data


_browsers_cache: dict = {"at": 0.0, "data": None}


def _azure_browsers() -> dict | None:
    """Running replicas of the sandbox Container App (needs Reader on that app)."""
    if time.time() - _browsers_cache["at"] < 10:
        return _browsers_cache["data"]
    _browsers_cache["at"] = time.time()
    try:
        import urllib.request
        from azure.identity import DefaultAzureCredential
        token = DefaultAzureCredential(exclude_interactive_browser_credential=True).get_token(
            "https://management.azure.com/.default").token
        req = urllib.request.Request(
            f"https://management.azure.com{SANDBOX_APP_ID}/revisions?api-version=2024-03-01",
            headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            revs = json.load(r).get("value", [])
        running = sum(int(v["properties"].get("replicas") or 0) for v in revs if v["properties"].get("active"))
        _browsers_cache["data"] = {"running": running, "desired": running}
    except Exception as e:  # noqa: BLE001 - the wall just hides the number
        obs.log("browsers_lookup_failed", level="warning", error=repr(e)[:200])
        _browsers_cache["data"] = None
    return _browsers_cache["data"]


def _browsers() -> dict | None:
    if SANDBOX_APP_ID:
        return _azure_browsers()
    if not ecs:
        return None
    try:
        svc = ecs.describe_services(cluster=ECS_CLUSTER, services=["sandbox"])["services"][0]
        return {"running": svc["runningCount"], "desired": svc["desiredCount"]}
    except Exception:  # noqa: BLE001
        return None


@app.get("/api/stats")
def stats():
    try:
        return {
            "detonate": queues.depth("detonate"),
            "verdict": queues.depth("verdict"),
            "dead_letter": queues.dead_letter_total(),
            "browsers": _browsers(),
        }
    except CloudError as e:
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
        "ttl": int(now + KEEP_DAYS * 86400),  # DynamoDB deletes old checks; on Azure the scheduled job does
    }
    store.put(item)
    obs.annotate("check_id", item["id"])
    return item


def _enqueue(queue: str, body: dict) -> None:
    with obs.subsegment("enqueue"):
        queues.send(queue, body, obs.trace_header())
    if queue == "detonate":
        _wake_sandbox()


_last_wake_check = {"at": 0.0}


def _wake_sandbox() -> None:
    """With scale to zero, start the first browser as soon as a link is queued.

    Waiting for CloudWatch to notice the queue would add a minute or more on
    top of the task's own start-up. Looked up at most every 20 s per API task;
    if the call fails, a CloudWatch alarm starts the task instead."""
    if not (SANDBOX_WAKE and ecs) or time.time() - _last_wake_check["at"] < 20:
        return
    _last_wake_check["at"] = time.time()
    try:
        svc = ecs.describe_services(cluster=ECS_CLUSTER, services=["sandbox"])["services"][0]
        if svc["desiredCount"] == 0:
            ecs.update_service(cluster=ECS_CLUSTER, service="sandbox", desiredCount=1)
            obs.metric("SandboxColdStarts", 1)
            obs.log("sandbox_woken")
    except Exception as e:  # noqa: BLE001
        obs.log("sandbox_wake_failed", level="warning", error=str(e))


def _cached_check(h: str) -> str | None:
    """A finished check of the same link in the last CACHE_HOURS, if any."""
    item = store.get(f"url#{h}")
    if item and float(item.get("expires_at", 0)) > time.time():
        return item["check_id"]
    return None


def _inflight_check(h: str) -> str | None:
    """A check of the same link that is still running (extension batches)."""
    item = store.get(f"inflight#{h}")
    if item and float(item.get("expires_at", 0)) > time.time():
        return item["check_id"]
    return None


def _mark_inflight(h: str, check_id: str) -> None:
    now = time.time()
    store.put({"id": f"inflight#{h}", "kind": "inflight", "check_id": check_id,
               "expires_at": now + CHECK_TIMEOUT_S, "ttl": int(now + 86400)})


def _brief(check_id: str) -> dict:
    v = store.get(check_id)
    if not v:
        return {"status": "queued"}
    # final_domain: where the link really ends up after redirects. The
    # extension compares it with the address shown in the link's text.
    return {"status": v.get("status"), "verdict": v.get("verdict"),
            "final_domain": (v.get("evidence") or {}).get("final_domain")}


def _get(check_id: str) -> dict:
    if not check_id.isalnum() or len(check_id) > 64:
        raise HTTPException(404, "Not found")
    item = store.get(check_id)
    if not item or item.get("kind") != "check":
        raise HTTPException(404, "Not found")
    return item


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
