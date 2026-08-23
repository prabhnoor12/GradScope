from .telemetry import SQLiteTelemetryRepository

class SQLiteTelemetryDomainRepository(SQLiteTelemetryRepository):
    """Named domain boundary for metrics, gradients, alerts, events, and drift."""
    pass
