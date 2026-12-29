import json

import httpx
from test_agent import REPORT

from triage_agent.agent import SYSTEM_PROMPT, TriageAgent
from triage_agent.config import Settings
from triage_agent.ollama import OllamaClient


def fake_server(replies):
    """An Ollama stand-in: returns the scripted messages and keeps the requests."""
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"message": replies.pop(0), "done_reason": "stop"})

    return requests, OllamaClient(host="http://ollama.test", transport=httpx.MockTransport(handle))


def tool_call(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


def test_agent_runs_unchanged_on_an_open_model(executor, alert):
    requests, client = fake_server([
        {"content": "", "tool_calls": [tool_call("list_pods", {"namespace": "checkout"}),
                                       tool_call("delete_pod", {"pod": "x"})]},
        {"content": "", "tool_calls": [tool_call("submit_report", REPORT)]},
    ])
    report = TriageAgent(client, executor, Settings(model="ollama/qwen3.5:9b")).triage(alert)

    assert report.stop == "report_submitted"
    assert report.model == "ollama/qwen3.5:9b"
    assert [c.is_error for c in report.tool_calls] == [False, True]  # write tools are still rejected

    first, second = requests
    assert first["model"] == "qwen3.5:9b"
    assert first["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert "submit_report" in [t["function"]["name"] for t in first["tools"]]
    results = [m for m in second["messages"] if m["role"] == "tool"]
    assert [m["tool_name"] for m in results] == ["list_pods", "delete_pod"]
    assert "OOMKilled" in results[0]["content"]
    assert results[1]["content"].startswith("Error: Unknown tool")


def test_plain_text_is_nudged_then_falls_back(executor, alert):
    requests, client = fake_server([{"content": "It is memory."}, {"content": "Still memory."}])
    report = TriageAgent(client, executor, Settings(model="ollama/small")).triage(alert)

    assert report.stop == "no_report"
    assert "submit_report" in requests[1]["messages"][-1]["content"]
