from fakes import FakeClient, Response, Text, ToolUse

from triage_agent.agent import SYSTEM_PROMPT, TriageAgent
from triage_agent.config import Settings

REPORT = {
    "summary": "checkout is OOMKilled after the 1.4.0 deploy.",
    "root_cause": "Memory limit of 128Mi is too low for the new cache warm-up.",
    "confidence": "high",
    "evidence": [{"source": "list_pods", "detail": "last_terminated_reason=OOMKilled"}],
    "next_steps": ["Raise the memory limit to 512Mi", "Or roll back to the previous revision"],
}


def make_agent(responses, executor, **settings):
    client = FakeClient(responses)
    return client, TriageAgent(client, executor, Settings(**settings))


def test_runs_tools_in_parallel_then_returns_report(executor, alert):
    client, agent = make_agent(
        [
            Response([ToolUse("t1", "list_pods", {"namespace": "checkout"}),
                      ToolUse("t2", "get_events", {"namespace": "checkout"})]),
            Response([ToolUse("t3", "submit_report", REPORT)]),
        ],
        executor,
    )

    report = agent.triage(alert)

    assert report.confidence.value == "high"
    assert report.stop == "report_submitted"
    assert [c.name for c in report.tool_calls] == ["list_pods", "get_events"]
    # Both tool results come back in ONE user message, matched by id.
    second_call_msgs = client.calls[1]["messages"]
    results = second_call_msgs[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert "OOMKilled" in results[0]["content"]


def test_request_shape_uses_cache_effort_and_fallbacks(executor, alert):
    client, agent = make_agent([Response([ToolUse("t1", "submit_report", REPORT)])], executor)
    agent.triage(alert)

    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["system"][0]["text"] == SYSTEM_PROMPT
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert call["output_config"] == {"effort": "high"}
    assert call["fallbacks"] == "default"
    assert [t["name"] for t in call["tools"]][-1] == "submit_report"
    assert all(t["strict"] for t in call["tools"])


def test_tool_errors_are_returned_to_model_not_raised(executor, alert):
    client, agent = make_agent(
        [
            Response([ToolUse("t1", "get_pod_logs", {"namespace": "nope", "pod": "x",
                                                      "previous": False, "tail_lines": 10})]),
            Response([ToolUse("t2", "submit_report", REPORT)]),
        ],
        executor,
    )
    report = agent.triage(alert)

    result = client.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert report.tool_calls[0].is_error


def test_write_tools_are_rejected(executor, alert):
    client, agent = make_agent(
        [
            Response([ToolUse("t1", "delete_pod", {"namespace": "checkout", "pod": "x"})]),
            Response([ToolUse("t2", "submit_report", REPORT)]),
        ],
        executor,
    )
    agent.triage(alert)
    result = client.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert "Unknown tool" in result["content"]


def test_nudges_once_then_falls_back_when_no_report(executor, alert):
    client, agent = make_agent(
        [
            Response([Text("I think it's memory.")], stop_reason="end_turn"),
            Response([Text("Still memory.")], stop_reason="end_turn"),
        ],
        executor,
    )
    report = agent.triage(alert)
    assert report.stop == "no_report"
    assert report.confidence.value == "low"
    assert "Still memory." in report.summary
    assert "submit_report" in client.calls[1]["messages"][-1]["content"]


def test_refusal_returns_low_confidence_report(executor, alert):
    _, agent = make_agent([Response([], stop_reason="refusal")], executor)
    report = agent.triage(alert)
    assert report.stop == "refused"


def test_turn_limit(executor, alert):
    looping = [Response([ToolUse(f"t{n}", "list_pods", {"namespace": "checkout"})])
               for n in range(3)]
    client, agent = make_agent(looping, executor, max_turns=3)
    report = agent.triage(alert)
    assert report.stop == "turn_limit"
    assert len(client.calls) == 3
    # The agent warned the model before the last turn.
    assert "one turn left" in client.calls[2]["messages"][-1]["content"][0]["text"]
