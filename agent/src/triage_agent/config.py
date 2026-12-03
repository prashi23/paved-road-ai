"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    model: str = "claude-opus-5-5"
    effort: str = "high"
    max_turns: int = 12
    max_tokens: int = 16000
    prometheus_url: str = "http://prometheus-operated.monitoring.svc:9090"
    argocd_namespace: str = "argocd"
    slack_webhook_url: str | None = None
    max_log_lines: int = 200
    demo: bool = False  # serve recorded reports for the UI; no cluster or API key needed

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model=os.getenv("TRIAGE_MODEL", cls.model),
            effort=os.getenv("TRIAGE_EFFORT", cls.effort),
            max_turns=int(os.getenv("TRIAGE_MAX_TURNS", cls.max_turns)),
            prometheus_url=os.getenv("PROMETHEUS_URL", cls.prometheus_url),
            argocd_namespace=os.getenv("ARGOCD_NAMESPACE", cls.argocd_namespace),
            slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL") or None,
            max_log_lines=int(os.getenv("TRIAGE_MAX_LOG_LINES", cls.max_log_lines)),
            demo=os.getenv("TRIAGE_DEMO", "").lower() in ("1", "true", "yes"),
        )
