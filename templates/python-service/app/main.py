"""__NAME__: a golden-path service. Owned by team __TEAM__."""

import os
import random
import time

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

SERVICE = "__NAME__"
app = FastAPI(title=SERVICE)

REQUESTS = Counter("http_requests_total", "HTTP requests", ["service", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Request latency", ["service", "path"])

# Demo-only failure switches, so you can watch the triage agent work.
# CHAOS_ERROR_RATE makes a release bad from the start, so a rollback is what fixes it.
CHAOS_ENABLED = os.getenv("CHAOS_ENABLED", "false") == "true"
CHAOS = {"error_rate": float(os.getenv("CHAOS_ERROR_RATE", "0")) if CHAOS_ENABLED else 0.0, "latency_s": 0.0}
_leak: list[bytes] = []


@app.middleware("http")
async def metrics(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        path = request.url.path
        if path != "/metrics":
            REQUESTS.labels(SERVICE, path, str(status)).inc()
            LATENCY.labels(SERVICE, path).observe(time.perf_counter() - start)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/")
def index():
    if CHAOS["latency_s"]:
        time.sleep(CHAOS["latency_s"])
    if random.random() < CHAOS["error_rate"]:
        raise HTTPException(status_code=500, detail="simulated failure")
    return {"service": SERVICE, "team": "__TEAM__"}


@app.post("/chaos")
def chaos(error_rate: float = 0.0, latency_s: float = 0.0, leak_mb: int = 0):
    if not CHAOS_ENABLED:
        raise HTTPException(status_code=403, detail="chaos disabled")
    CHAOS["error_rate"] = max(0.0, min(error_rate, 1.0))
    CHAOS["latency_s"] = max(0.0, min(latency_s, 5.0))
    for _ in range(max(0, min(leak_mb, 2048))):
        _leak.append(b"x" * 1024 * 1024)
    return {"chaos": CHAOS, "leaked_mb": len(_leak)}
