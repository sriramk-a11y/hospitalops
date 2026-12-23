"""OpenTelemetry setup. Spans go to the local Jaeger container over OTLP.

One run is one trace. Inside it there is a span for each graph step, each MCP call and
each model call, so Jaeger shows where the time and the tokens went.
"""

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from hospitalops.config import Settings


def setup_tracing(settings: Settings, service: str = "hospitalops") -> TracerProvider | None:
    """Send spans to Jaeger. Returns the provider, so the caller can flush it at the end."""
    if not settings.otel_exporter_otlp_endpoint:
        return None
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return provider
