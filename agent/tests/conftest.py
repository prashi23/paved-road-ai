import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from triage_agent.models import Alert  # noqa: E402
from triage_agent.tools import RecordedBackend, ToolExecutor  # noqa: E402

CLUSTER_DATA = {
    "pods": {
        "checkout": [
            {"name": "checkout-7d9f-abc", "phase": "Running", "ready": False, "restarts": 7,
             "waiting_reason": "CrashLoopBackOff", "last_terminated_reason": "OOMKilled",
             "images": ["ghcr.io/example/checkout:1.4.0"]}
        ]
    },
    "events": {
        "checkout": [
            {"type": "Warning", "reason": "BackOff", "object": "Pod/checkout-7d9f-abc",
             "message": "Back-off restarting failed container"}
        ]
    },
    "logs": {"checkout": {"checkout-7d9f-abc": "starting\nloading cache\n"}},
    "previous_logs": {
        "checkout": {"checkout-7d9f-abc": "\n".join(f"line {n}" for n in range(500))}
    },
    "deployments": {
        "checkout": {
            "checkout": {"containers": [{"image": "ghcr.io/example/checkout:1.4.0",
                                         "resources": {"limits": {"memory": "128Mi"}}}]}
        }
    },
    "deploy_history": {
        "checkout": {"history": [{"revision": "a1b2c3", "deployedAt": "2026-12-03T10:02:00Z"}]}
    },
    "prometheus": {"http_requests_total": {"resultType": "vector", "result": [{"value": [0, "12"]}]}},
}


@pytest.fixture
def executor() -> ToolExecutor:
    return ToolExecutor(RecordedBackend(CLUSTER_DATA), max_log_lines=50)


@pytest.fixture
def alert() -> Alert:
    return Alert(
        labels={"alertname": "KubePodCrashLooping", "namespace": "checkout", "pod": "checkout-7d9f-abc"},
        annotations={"summary": "Pod is crash looping"},
    )
