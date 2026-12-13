"""API against emulated AWS (moto): submit, cache, rate limit, read back."""
import json
import os
import time

import boto3
import pytest
from moto import mock_aws

os.environ.update(AWS_REGION="us-east-2", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  TABLE_NAME="checks", SCREENSHOT_BUCKET="shots", LOADTEST_TOKEN="secret-token",
                  RATE_LIMIT_PER_MIN="3", OCR_PROVIDER="none")


@pytest.fixture
def env():
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-2")
        ddb.create_table(
            TableName="checks", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": t} for n, t in
                                  (("id", "S"), ("kind", "S"), ("created_at", "N"))],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[{"IndexName": "recent", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "kind", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}]}])
        boto3.client("s3", region_name="us-east-2").create_bucket(
            Bucket="shots", CreateBucketConfiguration={"LocationConstraint": "us-east-2"})
        sqs = boto3.client("sqs", region_name="us-east-2")
        os.environ["DETONATE_QUEUE_URL"] = sqs.create_queue(QueueName="detonate")["QueueUrl"]
        os.environ["VERDICT_QUEUE_URL"] = sqs.create_queue(QueueName="verdict")["QueueUrl"]
        import importlib
        from fastapi.testclient import TestClient
        from app import main
        importlib.reload(main)
        yield TestClient(main.app), main, sqs


def drain(sqs, url):
    msgs = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def test_submit_queues_one_check_per_link(env):
    client, main, sqs = env
    r = client.post("/api/checks", json={"text": "Pay now at usps-help.top/pay or bit.ly/x. Call 212-555-0187"})
    assert r.status_code == 202
    checks = r.json()["checks"]
    assert [c["url"] for c in checks] == ["http://usps-help.top/pay", "http://bit.ly/x"]
    jobs = drain(sqs, os.environ["DETONATE_QUEUE_URL"])
    assert {j["url"] for j in jobs} == {"http://usps-help.top/pay", "http://bit.ly/x"}
    view = client.get(f"/api/checks/{checks[0]['id']}").json()
    assert view["status"] == "queued"
    stored = main.table.get_item(Key={"id": checks[0]["id"]})["Item"]
    assert "555" not in stored["message_text"]  # phone number redacted


def test_message_without_link_goes_straight_to_verdict(env):
    client, _, sqs = env
    r = client.post("/api/checks", json={"text": "This is the IRS. Pay with gift cards today."})
    assert r.json()["checks"][0]["url"] is None
    assert drain(sqs, os.environ["VERDICT_QUEUE_URL"])[0]["signals"] is None


def test_cache_hit_skips_the_sandbox(env):
    client, main, sqs = env
    from scamshield_common.urls import url_hash
    main.table.put_item(Item={"id": f"url#{url_hash('http://cached.com/')}", "kind": "cache",
                              "check_id": "oldcheck", "expires_at": int(time.time()) + 3600})
    r = client.post("/api/checks", json={"text": "cached.com"})
    assert r.json()["checks"] == [{"id": "oldcheck", "url": "http://cached.com/", "cached": True}]
    assert drain(sqs, os.environ["DETONATE_QUEUE_URL"]) == []


def test_rate_limit_and_loadtest_bypass(env):
    client, _, _ = env
    codes = [client.post("/api/checks", json={"text": f"a{i}.com"}).status_code for i in range(4)]
    assert codes == [202, 202, 202, 429]
    r = client.post("/api/checks", json={"text": "b.com"}, headers={"x-load-test-token": "secret-token"})
    assert r.status_code == 202


def test_rate_limit_is_shared_between_api_tasks(env):
    """The count lives in DynamoDB, so a second task (or a restart) sees it."""
    client, main, _ = env
    for i in range(3):
        assert client.post("/api/checks", json={"text": f"a{i}.com"}).status_code == 202
    main._hits.clear()  # what a different task, or a fresh deploy, would have in memory
    assert client.post("/api/checks", json={"text": "a9.com"}).status_code == 429
    counters = [i for i in main.table.scan()["Items"] if i["id"].startswith("rate#")]
    assert counters and all("ttl" in i for i in counters)  # they clean themselves up


def test_validation_and_404(env):
    client, _, _ = env
    assert client.post("/api/checks", json={"text": "   "}).status_code == 400
    assert client.get("/api/checks/does-not-exist").status_code == 404
    assert client.get("/api/checks/../../etc").status_code == 404


def test_recent_shows_only_finished_web_checks(env):
    client, main, _ = env
    now = time.time()
    for i, (status, source) in enumerate([("done", "web"), ("queued", "web"), ("done", "loadtest")]):
        main.table.put_item(Item={"id": f"c{i}", "kind": "check", "status": status, "source": source,
                                  "created_at": int(now) + i, "verdict": {"level": "dangerous"}})
    ids = [c["id"] for c in client.get("/api/recent").json()["checks"]]
    assert ids == ["c0"]


def test_pages_and_health(env):
    client, _, _ = env
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/readyz").status_code == 200
    assert "ScamShield" in client.get("/").text
    assert client.get("/qr.svg").text.startswith("<svg")
    stats = client.get("/api/stats").json()
    assert stats["detonate"]["waiting"] == 0


def test_config_samples(env, monkeypatch):
    client, main, _ = env
    assert client.get("/api/config").json() == {"samples": []}
    monkeypatch.setattr(main, "DEMO_BASE_URL", "http://demo")
    samples = client.get("/api/config").json()["samples"]
    assert len(samples) == 3 and all("http://demo/" in x["text"] for x in samples)


def test_links_batch_dedupes_and_reuses_running_checks(env):
    client, main, sqs = env
    from scamshield_common.urls import url_hash
    main.table.put_item(Item={"id": f"url#{url_hash('http://old.com/')}", "kind": "cache",
                              "check_id": "oldcheck", "expires_at": int(time.time()) + 3600})
    main.table.put_item(Item={"id": "oldcheck", "kind": "check", "status": "done",
                              "verdict": {"level": "dangerous", "headline": "Scam"}})
    r = client.post("/api/links", json={"urls": ["https://new.top/pay", "https://NEW.top/pay", "http://old.com", "not a link"]})
    assert r.status_code == 202
    checks = r.json()["checks"]
    assert [c["url"] for c in checks] == ["https://new.top/pay", "http://old.com/"]
    assert checks[1]["cached"] and checks[1]["verdict"]["level"] == "dangerous"
    assert len(drain(sqs, os.environ["DETONATE_QUEUE_URL"])) == 1
    stored = main.table.get_item(Key={"id": checks[0]["id"]})["Item"]
    assert stored["source"] == "extension" and stored.get("message_text") is None  # links only
    # Someone else's browser sees the same link while it's still being checked: same check.
    again = client.post("/api/links", json={"urls": ["https://new.top/pay"]}).json()["checks"]
    assert again[0]["id"] == checks[0]["id"]
    assert drain(sqs, os.environ["DETONATE_QUEUE_URL"]) == []


def test_links_batch_limits(env):
    client, _, _ = env
    assert client.post("/api/links", json={"urls": []}).status_code == 422
    assert client.post("/api/links", json={"urls": [f"a{i}.com" for i in range(21)]}).status_code == 422


def _png(img) -> bytes:
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_image_with_qr_code_is_checked(env):
    client, _, sqs = env
    import io
    import segno
    buf = io.BytesIO()
    segno.make("https://parking-pay.top/meter", error="m").save(buf, kind="png", scale=8, border=4)
    r = client.post("/api/images", files={"file": ("photo.png", buf.getvalue(), "image/png")})
    assert r.status_code == 202, r.text
    assert r.json()["found"]["qr_codes"] == 1
    assert r.json()["checks"][0]["url"] == "https://parking-pay.top/meter"
    assert drain(sqs, os.environ["DETONATE_QUEUE_URL"])[0]["url"] == "https://parking-pay.top/meter"


def test_image_text_is_read(env, monkeypatch):
    client, main, _ = env
    from PIL import Image
    monkeypatch.setattr(main.images, "ocr_text", lambda img, data: "USPS: update your address usps-fix.top/a")
    r = client.post("/api/images", files={"file": ("s.png", _png(Image.new("RGB", (50, 50), "white")), "image/png")})
    assert r.status_code == 202
    assert r.json()["checks"][0]["url"] == "http://usps-fix.top/a"


def test_image_errors(env):
    client, _, _ = env
    from PIL import Image
    assert client.post("/api/images", files={"file": ("x.png", b"not an image", "image/png")}).status_code == 400
    blank = _png(Image.new("RGB", (50, 50), "white"))
    assert client.post("/api/images", files={"file": ("b.png", blank, "image/png")}).status_code == 422


def test_insights_aggregates_recent_checks(env):
    client, main, _ = env
    now = int(time.time())
    rows = [("dangerous", {"brand": "USPS", "final_domain": "usps-help.top"}),
            ("dangerous", {"brand": "USPS", "final_domain": "usps-fee.top"}),
            ("suspicious", {"final_domain": "win-prize.xyz"}),
            ("likely_safe", {"final_domain": "wikipedia.org"})]
    for i, (level, ev) in enumerate(rows):
        main.table.put_item(Item={"id": f"i{i}", "kind": "check", "status": "done", "source": "web",
                                  "created_at": now - i, "verdict": {"level": level}, "evidence": ev,
                                  "timings": {"total_s": 10 + i}})
    data = client.get("/api/insights").json()
    assert data["total"] == 4
    assert data["levels"]["dangerous"] == 2
    assert data["brands"] == [["USPS", 2]]
    assert ["wikipedia.org", 1] not in data["domains"]  # only risky domains are listed
    assert data["tlds"][0] == [".top", 2]
    assert data["median_seconds"] == 12


def test_insights_uses_the_scheduled_summary_when_fresh(env):
    client, main, _ = env
    from scamshield_common import insights
    insights.save(main.store, {"total": 42, "levels": {}, "computed_at": int(time.time())})
    assert client.get("/api/insights").json()["total"] == 42


def test_scale_to_zero_starts_a_browser_when_a_link_arrives(env, monkeypatch):
    client, main, _ = env

    class FakeECS:
        desired, updates = 0, []

        def describe_services(self, cluster, services):
            return {"services": [{"desiredCount": self.desired, "runningCount": 0}]}

        def update_service(self, cluster, service, desiredCount):
            self.updates.append((service, desiredCount))
            self.desired = desiredCount

    fake = FakeECS()
    monkeypatch.setattr(main, "ecs", fake)
    monkeypatch.setattr(main, "SANDBOX_WAKE", True)
    monkeypatch.setattr(main, "ECS_CLUSTER", "scamshield")
    client.post("/api/checks", json={"text": "cold-start.com"})
    assert fake.updates == [("sandbox", 1)]
    client.post("/api/checks", json={"text": "second.com"})
    assert fake.updates == [("sandbox", 1)]  # already starting: no second call

    monkeypatch.setattr(main, "SANDBOX_WAKE", False)  # always-warm mode never touches ECS
    main._last_wake_check["at"] = 0
    fake.desired = 0
    client.post("/api/checks", json={"text": "third.com"})
    assert fake.updates == [("sandbox", 1)]
