"""HTTP service: Alertmanager posts alerts here; reports are served back as JSON."""

from __future__ import annotations

import logging
from collections import deque
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .agent import TriageAgent
from .config import Settings
from .models import Alert, AlertmanagerWebhook, TriageReport
from .notify import post_to_slack

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("triage_agent")

STATIC_DIR = Path(__file__).parent / "static"

# The page only talks to this server. Report text can contain attacker-written log lines, so no
# inline scripts and no third-party origins.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_app(agent: TriageAgent | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="triage-agent")
    reports: deque[TriageReport] = deque(maxlen=100)
    if settings.demo:
        from .demo import load_demo_reports

        reports.extend(load_demo_reports())
        log.info("demo mode: loaded %d recorded reports", len(reports))
    state: dict[str, TriageAgent | None] = {"agent": agent}

    def get_agent() -> TriageAgent:
        if state["agent"] is None:
            from .ollama import client_for
            from .tools import LiveBackend, ToolExecutor

            backend = LiveBackend(settings.prometheus_url, settings.argocd_namespace)
            state["agent"] = TriageAgent(
                client_for(settings.model), ToolExecutor(backend, settings.max_log_lines), settings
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

    @app.get("/meta")
    def meta() -> dict[str, object]:
        return {"demo": settings.demo, "mode": "demo" if settings.demo else "live", "version": __version__}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers=PAGE_HEADERS)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=8080)


if __name__ == "__main__":
    main()
