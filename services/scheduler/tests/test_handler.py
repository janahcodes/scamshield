"""The scheduled jobs against emulated AWS (moto)."""
import importlib
import io
import os
import time

import boto3
import pytest
from moto import mock_aws

os.environ.update(AWS_REGION="us-east-2", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  TABLE_NAME="checks", FEED_BUCKET="shots")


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
        import handler
        importlib.reload(handler)
        yield handler, boto3.resource("dynamodb", region_name="us-east-2").Table("checks")


def test_insights_job_writes_one_summary_item(env):
    handler, table = env
    now = int(time.time())
    for i, level in enumerate(["dangerous", "dangerous", "likely_safe"]):
        table.put_item(Item={"id": f"c{i}", "kind": "check", "status": "done", "source": "web",
                             "created_at": now - i, "verdict": {"level": level},
                             "evidence": {"brand": "USPS", "final_domain": "usps-help.top"}})
    assert handler.handler({"job": "insights"}) == {"total": 3}

    from scamshield_common import cloud, insights
    data = insights.load(cloud.store(), max_age_s=60)
    assert data["levels"] == {"dangerous": 2, "likely_safe": 1}
    assert data["brands"] == [["USPS", 2]]
    # The summary item has no "kind", so it never shows up in the recent-checks index.
    assert "kind" not in table.get_item(Key={"id": insights.SUMMARY_ID})["Item"]


def test_feed_job_saves_links_to_s3(env, monkeypatch):
    handler, _ = env
    body = b"https://bad.example/login\nnot a link\nhttps://evil.test/x\n"
    monkeypatch.setattr(handler.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))
    assert handler.handler({"job": "feed"}) == {"links": 2}
    saved = boto3.client("s3", region_name="us-east-2").get_object(Bucket="shots", Key="feeds/openphish.txt")
    assert saved["Body"].read() == b"https://bad.example/login\nhttps://evil.test/x"


def test_empty_feed_keeps_the_previous_copy(env, monkeypatch):
    handler, _ = env
    monkeypatch.setattr(handler.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"<html>error</html>"))
    with pytest.raises(RuntimeError):
        handler.handler({"job": "feed"})


def test_unknown_job_is_rejected(env):
    handler, _ = env
    with pytest.raises(ValueError):
        handler.handler({"job": "nope"})
