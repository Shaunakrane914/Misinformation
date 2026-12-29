"""Opt-in structured JSON logging with X-Request-ID correlation & OpenTelemetry span hooks.

- Correlation IDs are tracked via `request_id_var` (ContextVar) and injected into
  every log record automatically via `RequestIDLogFilter`.
- Structured JSON logging activates when `AEGIS_LOG_FORMAT=json` (preserving clean
  human-readable logs by default in local dev/tests).
- OpenTelemetry spans (`trace_span`) use `opentelemetry.trace` when installed with a
  safe no-op exporter by default (zero network traffic in tests), plus optional
  in-memory span recording for deterministic observability testing.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import os
import time
from typing import Any, Dict, Iterator, List, Optional

request_id_var: ContextVar[str] = ContextVar("aegis_request_id", default="-")

try:
    from opentelemetry import trace as _otel_trace
except ImportError:  # pragma: no cover
    _otel_trace = None


class RequestIDLogFilter(logging.Filter):
    """Attach the active X-Request-ID correlation ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonLogFormatter(logging.Formatter):
    """Structured single-line JSON log formatter with request_id correlation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_var.get()),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def configure_logging(*, force_json: Optional[bool] = None) -> bool:
    """Attach RequestIDLogFilter and enable JSON formatting if requested via AEGIS_LOG_FORMAT=json."""
    use_json = (
        force_json
        if force_json is not None
        else os.getenv("AEGIS_LOG_FORMAT", "").strip().lower() == "json"
    )
    root = logging.getLogger()
    req_filter = RequestIDLogFilter()
    for handler in root.handlers:
        if not any(isinstance(f, RequestIDLogFilter) for f in handler.filters):
            handler.addFilter(req_filter)
        if use_json:
            handler.setFormatter(JsonLogFormatter())
    return use_json


# Bounded in-memory span recorder (opt-in for diagnostics & tests; safe no-op exporter by default)
_recorded_spans: List[Dict[str, Any]] = []
_record_spans_enabled: bool = False


def enable_span_recording(enabled: bool = True) -> None:
    global _record_spans_enabled
    _record_spans_enabled = bool(enabled)
    if not enabled:
        _recorded_spans.clear()


def get_recorded_spans() -> List[Dict[str, Any]]:
    return list(_recorded_spans)


def clear_recorded_spans() -> None:
    _recorded_spans.clear()


@contextmanager
def trace_span(name: str, attributes: Optional[Dict[str, Any]] = None) -> Iterator[Dict[str, Any]]:
    """OpenTelemetry-compatible span context manager with safe no-op default."""
    attrs = dict(attributes or {})
    attrs.setdefault("aegis.request_id", request_id_var.get())
    started = time.perf_counter()
    span_info: Dict[str, Any] = {"name": name, "attributes": attrs, "status": "OK"}

    if _otel_trace is not None:
        tracer = _otel_trace.get_tracer("aegis.protocol")
        with tracer.start_as_current_span(name) as otel_span:
            for k, v in attrs.items():
                if v is not None:
                    try:
                        otel_span.set_attribute(str(k), v if isinstance(v, (bool, int, float, str)) else str(v))
                    except Exception:
                        pass
            try:
                yield span_info
            except Exception as exc:
                span_info["status"] = f"ERROR:{type(exc).__name__}"
                raise
            finally:
                span_info["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
                if _record_spans_enabled:
                    if len(_recorded_spans) >= 256:
                        _recorded_spans.pop(0)
                    _recorded_spans.append(span_info)
    else:
        try:
            yield span_info
        except Exception as exc:
            span_info["status"] = f"ERROR:{type(exc).__name__}"
            raise
        finally:
            span_info["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            if _record_spans_enabled:
                if len(_recorded_spans) >= 256:
                    _recorded_spans.pop(0)
                _recorded_spans.append(span_info)
