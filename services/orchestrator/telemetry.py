import base64
import os
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from guardrails import redact_pii

_INITIALIZED = False


def init_telemetry() -> None:
    """Configure global OpenTelemetry TracerProvider with Langfuse OTLP export if keys are set."""
    global _INITIALIZED
    if _INITIALIZED:
        return
    _INITIALIZED = True

    resource = Resource.create({"service.name": "dispatch-orchestrator"})
    provider = TracerProvider(resource=resource)

    pk = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    sk = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    base_url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")

    if pk and sk:
        token = base64.b64encode(f"{pk}:{sk}".encode("utf-8")).decode("utf-8")
        exporter = OTLPSpanExporter(
            endpoint=f"{base_url}/api/public/otel/v1/traces",
            headers={
                "Authorization": f"Basic {token}",
                "x-langfuse-ingestion-version": "4",
            },
            timeout=10.0,
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)


def get_tracer():
    return trace.get_tracer("dispatch.orchestrator")


def current_trace_id_hex() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    if ctx and ctx.is_valid:
        return format(ctx.trace_id, "032x")
    return None


def build_trace_url(trace_id: str | None) -> str | None:
    project_id = os.getenv("LANGFUSE_PROJECT_ID", "").strip()
    base_url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    if not trace_id or not project_id:
        return None
    return f"{base_url}/project/{project_id}/traces/{trace_id}"


def set_safe_attr(span: Any, key: str, value: Any) -> None:
    """Redact PII from string attributes before attaching them to exported spans."""
    if isinstance(value, str):
        span.set_attribute(key, redact_pii(value))
    elif value is not None:
        span.set_attribute(key, value)