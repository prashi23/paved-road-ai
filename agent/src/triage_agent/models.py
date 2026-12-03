"""Data models for alerts and triage reports."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Alert(BaseModel):
    """One alert from an Alertmanager webhook payload."""

    status: str = "firing"
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str | None = None
    fingerprint: str | None = None

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "UnknownAlert")

    @property
    def namespace(self) -> str | None:
        return self.labels.get("namespace")


class AlertmanagerWebhook(BaseModel):
    """Alertmanager webhook body (version 4)."""

    status: str = "firing"
    alerts: list[Alert] = Field(default_factory=list)
    commonLabels: dict[str, str] = Field(default_factory=dict)


class Confidence(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class Evidence(BaseModel):
    source: str = Field(description="Tool or signal the evidence came from")
    detail: str


class TriageReport(BaseModel):
    alert: str
    namespace: str | None = None
    summary: str
    root_cause: str
    confidence: Confidence
    evidence: list[Evidence]
    next_steps: list[str]
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    model: str | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    stop: str = "report_submitted"


class ToolCallRecord(BaseModel):
    """Audit record of one tool call the agent made."""

    name: str
    input: dict
    is_error: bool = False
    output_chars: int = 0
    turn: int = 0  # calls with the same turn were requested together, in parallel
    output_preview: str = ""  # start of the tool output (or the error), for the UI timeline


TriageReport.model_rebuild()
