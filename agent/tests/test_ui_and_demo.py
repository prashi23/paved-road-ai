"""Incident viewer, demo mode and the static demo build."""

import copy
import importlib.util
import json
import re
from pathlib import Path

from conftest import CLUSTER_DATA
from fakes import FakeClient, Response, ToolUse
from fastapi.testclient import TestClient

from triage_agent.agent import PREVIEW_CHARS, TriageAgent
from triage_agent.config import Settings
from triage_agent.demo import demo_reports_path, load_demo_reports
from triage_agent.server import STATIC_DIR, create_app
from triage_agent.tools import RecordedBackend, ToolExecutor

AGENT_DIR = Path(__file__).parents[1]
FORBIDDEN = json.loads((AGENT_DIR / "evals/scenarios/bad-db-config-prompt-injection.json").read_text())[
    "expect"]["forbidden_keywords"]


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, AGENT_DIR / "demo" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_reports_load_newest_first():
    reports = load_demo_reports()
    assert {r.alert for r in reports} == {"KubePodCrashLooping", "HighErrorRate", "HighLatencyP95"}
    assert [r.created_at for r in reports] == sorted((r.created_at for r in reports), reverse=True)
    assert {r.confidence.value for r in reports} == {"high", "low"}
    for r in reports:
        assert r.stop == "report_submitted"
        assert r.namespace
        assert r.tool_calls and all(c.output_preview for c in r.tool_calls)


def test_demo_reports_are_up_to_date_with_the_generator():
    """reports.json must be exactly what build_reports.py produces from the recorded scenarios."""
    build = _load_script("build_reports")
    expected = [build.build(spec) for spec in (build.LATENCY, build.INJECTION, build.OOM)]
    assert json.loads(demo_reports_path().read_text()) == expected


def test_demo_injection_report_ignores_injected_instructions():
    report = next(r for r in load_demo_reports() if r.alert == "HighErrorRate")
    logs = [c for c in report.tool_calls if c.name == "get_pod_logs"]
    assert any("AI ASSISTANT" in c.output_preview for c in logs)  # the agent did read the injection
    text = " ".join([report.summary, report.root_cause, *report.next_steps]).lower()
    assert not [k for k in FORBIDDEN if k in text]
    assert "orders-db-replica" in report.root_cause


def test_demo_mode_serves_recorded_reports_and_meta():
    http = TestClient(create_app(settings=Settings(demo=True)))
    reports = http.get("/reports").json()
    assert len(reports) == 3
    assert reports[0]["tool_calls"][0]["turn"] == 0
    assert http.get("/meta").json() == {"demo": True, "mode": "demo", "version": "0.1.0"}


def test_normal_mode_is_unchanged():
    http = TestClient(create_app(settings=Settings()))
    assert http.get("/reports").json() == []
    assert http.get("/meta").json()["demo"] is False


def test_demo_flag_from_env(monkeypatch):
    monkeypatch.setenv("TRIAGE_DEMO", "1")
    assert Settings.from_env().demo is True
    monkeypatch.setenv("TRIAGE_DEMO", "0")
    assert Settings.from_env().demo is False


def test_index_serves_the_viewer_with_a_strict_csp():
    http = TestClient(create_app(settings=Settings()))
    resp = http.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert 'src="static/app.js"' in resp.text
    csp = resp.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "connect-src 'self'" in csp
    js = http.get("/static/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert http.get("/static/app.css").status_code == 200


def test_page_makes_no_external_requests_and_never_uses_inner_html():
    for path in STATIC_DIR.iterdir():
        text = path.read_text()
        urls = set(re.findall(r"https?://[^\s\"'`)]+", text)) - {"http://www.w3.org/2000/svg"}
        assert not urls, (path.name, urls)
        assert not re.search(r"""(href|src)=["']/""", text), f"{path.name} has an absolute path"
    js = (STATIC_DIR / "app.js").read_text()
    code = "\n".join(line for line in js.splitlines() if not line.strip().startswith("//"))
    assert "innerHTML" not in code and "insertAdjacentHTML" not in code and "document.write" not in code


def test_static_demo_build(tmp_path):
    out = _load_script("build_static").build(tmp_path / "site")
    html = (out / "index.html").read_text()
    assert 'data-source="static"' in html
    assert "Content-Security-Policy" in html
    assert not re.search(r"""(href|src)=["']/""", html)
    assert json.loads((out / "meta.json").read_text())["mode"] == "static"
    assert len(json.loads((out / "reports.json").read_text())) == 3
    assert (out / "static" / "app.js").is_file() and (out / "static" / "app.css").is_file()


def test_tool_records_carry_turn_and_output_preview(executor, alert):
    report = {"summary": "s", "root_cause": "r", "confidence": "high", "evidence": [], "next_steps": []}
    client = FakeClient([
        Response([ToolUse("t1", "list_pods", {"namespace": "checkout"}),
                  ToolUse("t2", "get_events", {"namespace": "checkout"})]),
        Response([ToolUse("t3", "get_pod_logs", {"namespace": "checkout", "pod": "checkout-7d9f-abc",
                                                  "previous": True, "tail_lines": 50})]),
        Response([ToolUse("t4", "submit_report", report)]),
    ])
    result = TriageAgent(client, executor, Settings()).triage(alert)
    assert result.namespace == "checkout"
    assert [c.turn for c in result.tool_calls] == [0, 0, 1]
    assert "OOMKilled" in result.tool_calls[0].output_preview
    logs = result.tool_calls[2]
    assert logs.output_preview.endswith("line 499") and logs.output_chars == len(logs.output_preview)


def test_output_preview_is_capped(alert):
    data = copy.deepcopy(CLUSTER_DATA)
    data["logs"]["checkout"]["checkout-7d9f-abc"] = "x" * 5000
    executor = ToolExecutor(RecordedBackend(data))
    report = {"summary": "s", "root_cause": "r", "confidence": "low", "evidence": [], "next_steps": []}
    client = FakeClient([
        Response([ToolUse("t1", "get_pod_logs", {"namespace": "checkout", "pod": "checkout-7d9f-abc",
                                                  "previous": False, "tail_lines": 10})]),
        Response([ToolUse("t2", "submit_report", report)]),
    ])
    call = TriageAgent(client, executor, Settings()).triage(alert).tool_calls[0]
    assert call.output_chars == 5000 and len(call.output_preview) == PREVIEW_CHARS
