import pytest
from fakes import FakeClient, Response, ToolUse
from fastapi.testclient import TestClient

from triage_agent.agent import TriageAgent
from triage_agent.config import Settings
from triage_agent.server import create_app
from triage_agent.tools import TOOL_DEFINITIONS, ToolError


def test_log_lines_are_capped(executor):
    out = executor.run("get_pod_logs", {"namespace": "checkout", "pod": "checkout-7d9f-abc",
                                        "previous": True, "tail_lines": 1000})
    lines = out.splitlines()
    assert len(lines) == 50
    assert lines[-1] == "line 499"


def test_unknown_tool_raises(executor):
    with pytest.raises(ToolError):
        executor.run("exec_in_pod", {})


def test_prometheus_range_is_clamped(executor):
    calls = []
    executor.backend.query_prometheus = lambda q, m: calls.append(m) or {"result": []}
    executor.run("query_prometheus", {"query": "up", "range_minutes": 9999})
    assert calls == [180]


def test_all_tools_are_strict_and_closed():
    for tool in TOOL_DEFINITIONS:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_webhook_triages_firing_alerts_only(executor):
    report = {"summary": "s", "root_cause": "r", "confidence": "medium",
              "evidence": [], "next_steps": []}
    client = FakeClient([Response([ToolUse("t1", "submit_report", report)])])
    agent = TriageAgent(client, executor, Settings())
    app = create_app(agent=agent, settings=Settings())
    http = TestClient(app)

    body = {
        "status": "firing",
        "alerts": [
            {"status": "firing", "labels": {"alertname": "HighErrorRate", "namespace": "checkout"}},
            {"status": "resolved", "labels": {"alertname": "Old"}},
        ],
    }
    resp = http.post("/alertmanager", json=body)
    assert resp.status_code == 202
    assert resp.json() == {"accepted": 1}

    reports = http.get("/reports").json()
    assert len(reports) == 1
    assert reports[0]["alert"] == "HighErrorRate"


def test_a_rollout_reads_like_a_deployment_and_hides_env_values():
    from triage_agent.tools import describe_rollout

    got = describe_rollout({
        "spec": {"replicas": 2, "template": {"spec": {"containers": [
            {"name": "app", "image": "shop:2", "env": [{"name": "DB_PASSWORD", "value": "hunter2"}]}]}}},
        "status": {"phase": "Degraded", "abort": True, "message": "RolloutAborted: error-rate failed",
                   "readyReplicas": 2, "stableRS": "aaa", "currentPodHash": "bbb"},
    })
    assert got["canary"]["aborted"] and got["canary"]["stable_hash"] == "aaa"
    assert got["containers"][0]["env_names"] == ["DB_PASSWORD"]
    assert "hunter2" not in str(got)
