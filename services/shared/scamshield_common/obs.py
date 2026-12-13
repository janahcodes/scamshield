"""Observability helpers: structured logs, metrics and distributed traces.

TRACING picks the backend: "xray" (AWS), "azure" (Application Insights via
OpenTelemetry) or off. The same calls work for all three.

Azure  - logs: stdout goes to Log Analytics (ContainerAppConsoleLogs).
         metrics: OpenTelemetry counters/histograms -> Application Insights
         customMetrics. traces: OpenTelemetry spans; the W3C traceparent
         travels inside each queue message, so one check is one end-to-end
         transaction api -> sandbox -> verdict in Application Insights.

AWS:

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
_MODE = os.environ.get("TRACING", "off").lower()
TRACING = _MODE == "xray"
AZURE = _MODE == "azure" and bool(os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"))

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

if AZURE:  # pragma: no cover - needs Application Insights
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry import metrics as _otel_metrics
    from opentelemetry import trace as _otel_trace
    from opentelemetry.propagate import extract as _extract
    from opentelemetry.propagate import inject as _inject

    os.environ.setdefault("OTEL_SERVICE_NAME", SERVICE)
    # Logs stay on stdout (Log Analytics); App Insights gets traces and metrics.
    # Azure SDK spans are off: every idle queue poll (once a second per
    # worker) would be its own trace. The named steps below (enqueue,
    # upload_screenshot, ...) still show where time goes inside each check.
    configure_azure_monitor(enable_live_metrics=True, logger_name="scamshield.otel",
                            instrumentation_options={"azure_sdk": {"enabled": False}})
    _tracer = _otel_trace.get_tracer("scamshield")
    _meter = _otel_metrics.get_meter("scamshield")
    _instruments: dict = {}
    _lock = threading.Lock()


def _azure_metric(name: str, value: float, unit: str, dims: dict) -> None:  # pragma: no cover
    with _lock:
        inst = _instruments.get(name)
        if inst is None:
            if unit == "Count":
                inst = _meter.create_counter(name, unit="1")
            else:  # seconds, dollars: distributions, so the dashboard can show p50/p95 and sums
                inst = _meter.create_histogram(name, unit={"Seconds": "s"}.get(unit, ""))
            _instruments[name] = inst
    if hasattr(inst, "add"):
        inst.add(value, dims)
    else:
        inst.record(value, dims)


def instrument_fastapi(app) -> None:
    """Trace every HTTP request (Azure). Called with the app object, because
    the app module imports FastAPI before tracing is configured."""
    if AZURE:  # pragma: no cover
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz,static")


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
    if AZURE:  # pragma: no cover
        _azure_metric(name, value, unit, dims)
        return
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
    if AZURE:  # pragma: no cover
        ctx = _extract({"traceparent": trace_header}) if trace_header else None
        with _tracer.start_as_current_span(name, context=ctx, kind=_otel_trace.SpanKind.CONSUMER
                                           if trace_header else _otel_trace.SpanKind.SERVER) as span:
            _local.trace_id = format(span.get_span_context().trace_id, "032x")
            try:
                yield
            except Exception as e:
                span.record_exception(e)
                span.set_status(_otel_trace.Status(_otel_trace.StatusCode.ERROR))
                raise
            finally:
                _local.trace_id = None
        return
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
    if AZURE:  # pragma: no cover
        with _tracer.start_as_current_span(name):
            yield
        return
    if not TRACING:
        yield
        return
    with xray_recorder.in_subsegment(name):  # pragma: no cover
        yield


def annotate(key: str, value) -> None:
    """Searchable key/value on the current segment, e.g. check_id."""
    if AZURE:  # pragma: no cover
        _otel_trace.get_current_span().set_attribute(key, value)
        return
    if not TRACING:
        return
    seg = xray_recorder.current_segment()  # pragma: no cover
    if seg is not None:
        seg.put_annotation(key, value)


def trace_header() -> str | None:
    """Header to put on an outgoing queue message so the next service joins this trace."""
    if AZURE:  # pragma: no cover
        carrier: dict = {}
        _inject(carrier)
        return carrier.get("traceparent")
    if not TRACING:
        return None
    entity = xray_recorder.current_subsegment() or xray_recorder.current_segment()  # pragma: no cover
    if entity is None:
        return None
    return f"Root={entity.trace_id};Parent={entity.id};Sampled=1"
