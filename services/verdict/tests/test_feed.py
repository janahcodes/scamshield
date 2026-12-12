"""The verdict worker reads the phishing feed the scheduled job saved to S3."""
import os

import boto3
from moto import mock_aws

from verdict import enrich


def test_feed_is_read_from_s3(monkeypatch):
    os.environ.update(AWS_REGION="us-east-2", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-2")
        s3.create_bucket(Bucket="shots", CreateBucketConfiguration={"LocationConstraint": "us-east-2"})
        s3.put_object(Bucket="shots", Key="feeds/openphish.txt",
                      Body=b"https://parcel-fee-help.top/pay\nhttps://sites.example.com/scam-page")
        monkeypatch.setattr(enrich, "FEED_BUCKET", "shots")
        monkeypatch.setattr(enrich, "_feed_loaded_at", 0.0)
        assert enrich.feed_match(["https://parcel-fee-help.top/pay/"], []) is True
        assert enrich.feed_match([], ["parcel-fee-help.top"]) is True
        assert enrich.feed_match([], ["example.com"]) is False  # a shared host is not marked whole
