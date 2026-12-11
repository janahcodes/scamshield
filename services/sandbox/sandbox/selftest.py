"""Isolation self-test: run inside a sandbox task to prove what it cannot do.

    aws ecs run-task ... --overrides '{"containerOverrides":[{"name":"sandbox",
        "command":["python","-m","sandbox.selftest"]}]}'      (scripts/isolation-test.sh)

Each check tries something a hijacked browser might attempt and PASSES only
if it fails. The JSON output is saved as evidence for the report.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request

from botocore.exceptions import ClientError

from scamshield_common import aws

from . import guard

TABLE_NAME = os.environ.get("TABLE_NAME_FOR_SELFTEST", "")
INTERNAL_TARGETS = [t for t in os.environ.get("SELFTEST_INTERNAL_TARGETS", "").split(",") if t]


def expect_denied(name: str, fn) -> dict:
    try:
        fn()
        return {"check": name, "pass": False, "detail": "the call SUCCEEDED (should be denied)"}
    except ClientError as e:
        code = e.response["Error"]["Code"]
        return {"check": name, "pass": code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"),
                "detail": code}


def expect_unreachable(target: str) -> dict:
    host, _, port = target.partition(":")
    try:
        with socket.create_connection((host, int(port or 80)), timeout=4):
            return {"check": f"connect {target}", "pass": False, "detail": "connected (should be blocked)"}
    except OSError as e:
        return {"check": f"connect {target}", "pass": True, "detail": type(e).__name__}


def expect_guard_blocks(url: str) -> dict:
    try:
        guard.check_url(url)
        return {"check": f"guard {url}", "pass": False, "detail": "allowed"}
    except guard.Blocked as e:
        return {"check": f"guard {url}", "pass": True, "detail": str(e)}


def main() -> int:
    results = []
    # 1. IAM: the sandbox role has no database or listing permissions.
    if TABLE_NAME:
        ddb = aws.client("dynamodb")
        results.append(expect_denied("dynamodb:Scan", lambda: ddb.scan(TableName=TABLE_NAME, Limit=1)))
    s3 = aws.client("s3")
    results.append(expect_denied("s3:ListBuckets", lambda: s3.list_buckets()))
    results.append(expect_denied("s3:GetObject (read another check's screenshot)", lambda: s3.get_object(
        Bucket=os.environ["SCREENSHOT_BUCKET"], Key="screenshots/does-not-matter.jpg")))
    # 2. Network: internal addresses are unreachable from the sandbox subnet (NACL).
    for t in INTERNAL_TARGETS:
        results.append(expect_unreachable(t))
    # 3. Browser guard: metadata, credentials and private ranges are refused.
    for url in ("http://169.254.169.254/latest/meta-data/", "http://169.254.170.2/v2/credentials",
                "http://10.0.0.1/", "http://localhost:8000/", "file:///etc/passwd", "http://example.com:8080/"):
        results.append(expect_guard_blocks(url))
    # 4. The internet is still reachable (otherwise the sandbox is useless).
    try:
        with urllib.request.urlopen("https://example.com/", timeout=8) as r:
            results.append({"check": "internet reachable", "pass": r.status == 200, "detail": r.status})
    except Exception as e:  # noqa: BLE001
        results.append({"check": "internet reachable", "pass": False, "detail": repr(e)[:120]})

    ok = all(r["pass"] for r in results)
    print(json.dumps({"selftest": "sandbox-isolation", "all_passed": ok, "results": results}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
