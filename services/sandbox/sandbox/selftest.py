"""Isolation self-test: run inside a sandbox task to prove what it cannot do.

    AWS:   aws ecs run-task ... with command python -m sandbox.selftest   (scripts/isolation-test.sh)
    Azure: az containerapp job start ... (the sandbox-selftest job)        (scripts/azure/isolation-test.sh)

Each check tries something a hijacked browser might attempt and PASSES only
if it fails. The JSON output is saved as evidence for the report.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request

from scamshield_common import cloud

from . import guard

TABLE_NAME = os.environ.get("TABLE_NAME_FOR_SELFTEST", "")
INTERNAL_TARGETS = [t for t in os.environ.get("SELFTEST_INTERNAL_TARGETS", "").split(",") if t]


DENIED = ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation",  # AWS
          "AuthorizationPermissionMismatch", "AuthorizationFailure", "AuthorizationFailed")  # Azure


def expect_denied(name: str, fn) -> dict:
    try:
        fn()
        return {"check": name, "pass": False, "detail": "the call SUCCEEDED (should be denied)"}
    except Exception as e:  # noqa: BLE001 - botocore ClientError or azure HttpResponseError
        code = getattr(e, "error_code", None)
        if code is None and hasattr(e, "response") and isinstance(getattr(e, "response"), dict):
            code = e.response.get("Error", {}).get("Code")
        if code is None and getattr(e, "status_code", None) == 403:
            code = "AuthorizationFailure"
        return {"check": name, "pass": str(code) in DENIED, "detail": str(code or repr(e)[:120])}


def _permission_checks() -> list[dict]:
    if cloud.CLOUD == "azure":
        from azure.data.tables import TableClient
        from azure.storage.blob import BlobServiceClient
        account = os.environ["AZURE_STORAGE_ACCOUNT"]
        cred = cloud._azure_credential()
        table = TableClient(f"https://{account}.table.core.windows.net", os.environ.get("TABLE_NAME", "checks"),
                            credential=cred)
        blobs = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=cred)
        shots = blobs.get_container_client(os.environ["SCREENSHOT_BUCKET"])
        return [
            expect_denied("table: read the checks database", lambda: next(iter(table.list_entities()), None)),
            expect_denied("blob: list containers", lambda: next(iter(blobs.list_containers()), None)),
            expect_denied("blob: read another check's screenshot",
                          lambda: shots.download_blob("screenshots/does-not-matter.jpg").readall()),
        ]
    from scamshield_common import aws
    out = []
    if TABLE_NAME:
        ddb = aws.client("dynamodb")
        out.append(expect_denied("dynamodb:Scan", lambda: ddb.scan(TableName=TABLE_NAME, Limit=1)))
    s3 = aws.client("s3")
    out.append(expect_denied("s3:ListBuckets", lambda: s3.list_buckets()))
    out.append(expect_denied("s3:GetObject (read another check's screenshot)", lambda: s3.get_object(
        Bucket=os.environ["SCREENSHOT_BUCKET"], Key="screenshots/does-not-matter.jpg")))
    return out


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
    # 1. Identity: the sandbox has no database, listing or read permissions.
    results += _permission_checks()
    # 2. Network: internal addresses are unreachable from the sandbox.
    for t in INTERNAL_TARGETS:
        results.append(expect_unreachable(t))
    # 3. Browser guard: metadata, credentials and private ranges are refused.
    for url in ("http://169.254.169.254/latest/meta-data/", "http://169.254.170.2/v2/credentials",
                "http://localhost:42356/msi/token",  # Container Apps managed-identity endpoint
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
