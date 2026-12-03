"""HTTP service: Alertmanager posts alerts here; reports are served back as JSON."""

from __future__ import annotations

import logging
from collections import deque

from fastapi import BackgroundTasks, FastAPI

from .agent import TriageAgent
from .config import Settings
from .models import Alert, AlertmanagerWebhook, TriageReport
from .notify import post_to_slack

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("triage_agent")


def create_app(agent: TriageAgent | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="triage-agent")
    reports: deque[TriageReport] = deque(maxlen=100)
    state: dict[str, TriageAgent | None] = {"agent": agent}

    def get_agent() -> TriageAgent:
        if state["agent"] is None:
            import anthropic

            from .tools import LiveBackend, ToolExecutor

            backend = LiveBackend(settings.prometheus_url, settings.argocd_namespace)
            state["agent"] = TriageAgent(
                anthropic.Anthropic(), ToolExecutor(backend, settings.max_log_lines), settings
            )
        return state["agent"]

    def run_triage(alert: Alert) -> None:
        try:
            report = get_agent().triage(alert)
        except Exception:
            log.exception("triage failed for %s", alert.name)
            return
        reports.appendleft(report)
        log.info("report alert=%s confidence=%s", report.alert, report.confidence.value)
        if settings.slack_webhook_url:
            try:
                post_to_slack(settings.slack_webhook_url, report)
            except Exception:
                log.exception("slack post failed")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/alertmanager", status_code=202)
    def alertmanager(body: AlertmanagerWebhook, tasks: BackgroundTasks) -> dict[str, int]:
        firing = [a for a in body.alerts if a.status == "firing"]
        for alert in firing:
            tasks.add_task(run_triage, alert)
        return {"accepted": len(firing)}

    @app.get("/reports")
    def list_reports() -> list[TriageReport]:
        return list(reports)

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=8080)


if __name__ == "__main__":
    main()
