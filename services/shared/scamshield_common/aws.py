"""AWS clients and the small conversions DynamoDB needs.

Endpoints come from the standard AWS environment variables, so the same code
talks to real AWS or, when AWS_ENDPOINT_URL is set, to the local emulator.
"""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

# Fail fast instead of hanging when a dependency is down; the SDK's standard
# retry mode backs off on throttling.
BOTO_CONFIG = Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 4, "mode": "standard"})
# SQS long polling holds a receive call open for up to 20 s, so the read
# timeout must be longer. Otherwise the client gives up on a call whose
# message SQS has already handed out, and that message stays hidden until its
# visibility timeout runs out (found in local end-to-end testing).
SQS_CONFIG = BOTO_CONFIG.merge(Config(read_timeout=30))


def session() -> boto3.session.Session:
    return boto3.session.Session(region_name=os.environ.get("AWS_REGION", "us-east-2"))


def client(name: str):
    return session().client(name, config=SQS_CONFIG if name == "sqs" else BOTO_CONFIG)


def table(name: str):
    return session().resource("dynamodb", config=BOTO_CONFIG).Table(name)


def to_dynamo(value):
    """DynamoDB stores numbers as Decimal and rejects floats."""
    return json.loads(json.dumps(value, default=str), parse_float=Decimal)


def from_dynamo(value):
    """Turn Decimals back into ints and floats so the value is JSON-friendly."""
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def message_attrs(trace_header: str | None) -> dict:
    """SQS message attributes carrying the X-Ray trace header, if tracing is on."""
    if not trace_header:
        return {}
    return {"trace": {"DataType": "String", "StringValue": trace_header}}


def trace_from(message: dict) -> str | None:
    return message.get("MessageAttributes", {}).get("trace", {}).get("StringValue")


def receive(sqs, pause_s: float = 5, **kwargs) -> list[dict]:
    """Long-poll a queue for messages; [] if the call fails.

    A network blip, throttling or a brief SQS outage is logged and the
    worker's loop simply asks again after a short pause, instead of the
    exception killing the worker (found when a laptop slept during local
    testing and both workers exited)."""
    try:
        return sqs.receive_message(**kwargs).get("Messages", [])
    except (BotoCoreError, ClientError) as e:
        from . import obs
        obs.log("receive_failed", level="warning", error=str(e)[:200])
        obs.metric("ReceiveErrors", 1)
        time.sleep(pause_s)
        return []
