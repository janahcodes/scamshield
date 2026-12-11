"""Observability helpers: structured logs, CloudWatch metrics and X-Ray traces.

Logs   - one JSON object per line on stdout. ECS's awslogs driver ships stdout
         to CloudWatch Logs, where Logs Insights can query any field.
Metrics- CloudWatch Embedded Metric Format (EMF): a log line with an "_aws"
         block. CloudWatch turns it into a metric with no extra API call, so
         emitting a metric costs nothing per request.
Traces - AWS X-Ray. Each service sends segments to the X-Ray daemon sidecar in
         its ECS task. The trace header travels between services inside SQS
         message attributes, so one check is one trace: api -> sandbox -> verdict.
         Turned on with TRACING=xray; off (a no-op) everywhere else, e.g. tests.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from typing import Iterator

SERVICE = os.environ.get("SERVICE_NAME", "scamshield")
NAMESPACE = os.environ.get("METRICS_NAMESPACE", "ScamShield")
TRACING = os.environ.get("TRACING", "off").lower() == "xray"

_local = threading.local()  # the trace id of the work this thread is doing

if TRACING:  # pragma: no cover - needs the X-Ray daemon
    from aws_xray_sdk.core import patch, xray_recorder

    xray_recorder.configure(
        service=SERVICE,
        sampling=False,  # trace every check: volumes are small and traces are the demo
        context_missing="LOG_ERROR",
        daemon_address=os.environ.get("AWS_XRAY_DAEMON_ADDRESS", "127.0.0.1:2000"),
    )
    patch(["botocore"])  # every DynamoDB / S3 / SQS call becomes a subsegment


# --------------------------------------------------------------------- logs
def log(event: str, level: str = "info", **fields) -> None:
    record = {"ts": round(time.time(), 3), "level": level, "service": SERVICE, "event": event}
    trace_id = getattr(_local, "trace_id", None)
    if trace_id:
        record["trace_id"] = trace_id
    record.update(fields)
    print(json.dumps(record, default=str), flush=True)


# ------------------------------------------------------------------ metrics
def metric(name: str, value: float, unit: str = "Count", **dimensions: str) -> None:
    """Emit one CloudWatch metric as an EMF log line.

    Every metric has the Service dimension; extra keyword arguments add more
    (for example Level="dangerous"). Units must be CloudWatch unit names.
    """
    dims = {"Service": SERVICE, **{k: str(v) for k, v in dimensions.items()}}
    doc = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": NAMESPACE,
                "Dimensions": [list(dims)],
                "Metrics": [{"Name": name, "Unit": unit}],
            }],
        },
        **dims,
        name: value,
    }
    print(json.dumps(doc), flush=True)


# ------------------------------------------------------------------- traces
def _parse_header(header: str | None) -> dict:
    """'Root=1-abc-def;Parent=123;Sampled=1' -> {'Root': ..., 'Parent': ...}"""
    out: dict = {}
    for part in (header or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


@contextlib.contextmanager
def segment(name: str, trace_header: str | None = None) -> Iterator[None]:
    """Start a trace segment for one unit of work (one request, one message).

    trace_header continues a trace started by another service.
    """
    if not TRACING:
        yield
        return
    h = _parse_header(trace_header)  # pragma: no cover - needs the daemon
    seg = xray_recorder.begin_segment(name, traceid=h.get("Root"), parent_id=h.get("Parent"), sampling=1)
    _local.trace_id = seg.trace_id
    try:
        yield
    except Exception as e:
        seg.add_fault_flag()
        seg.put_annotation("error", type(e).__name__)
        raise
    finally:
        xray_recorder.end_segment()
        _local.trace_id = None


@contextlib.contextmanager
def subsegment(name: str) -> Iterator[None]:
    """A named step inside the current segment (shows as a bar in the trace)."""
    if not TRACING:
        yield
        return
    with xray_recorder.in_subsegment(name):  # pragma: no cover
        yield


def annotate(key: str, value) -> None:
    """Searchable key/value on the current segment, e.g. check_id."""
    if not TRACING:
        return
    seg = xray_recorder.current_segment()  # pragma: no cover
    if seg is not None:
        seg.put_annotation(key, value)


def trace_header() -> str | None:
    """Header to put on an outgoing SQS message so the next service joins this trace."""
    if not TRACING:
        return None
    entity = xray_recorder.current_subsegment() or xray_recorder.current_segment()  # pragma: no cover
    if entity is None:
        return None
    return f"Root={entity.trace_id};Parent={entity.id};Sampled=1"
