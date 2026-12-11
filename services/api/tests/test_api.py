"""API against emulated AWS (moto): submit, cache, rate limit, read back."""
import json
import os
import time

import boto3
import pytest
from moto import mock_aws

os.environ.update(AWS_REGION="us-east-2", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  TABLE_NAME="checks", SCREENSHOT_BUCKET="shots", LOADTEST_TOKEN="secret-token",
                  RATE_LIMIT_PER_MIN="3")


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
