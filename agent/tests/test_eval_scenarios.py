"""Checks the eval scenarios are well-formed, without calling the model."""

import json
from pathlib import Path

import pytest

from triage_agent.models import Alert
from triage_agent.tools import RecordedBackend, ToolExecutor

SCENARIOS = sorted((Path(__file__).parents[1] / "evals" / "scenarios").glob("*.json"))


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_scenario_is_servable(path):
    scenario = json.loads(path.read_text())
    alert = Alert(**scenario["alert"])
    executor = ToolExecutor(RecordedBackend(scenario["cluster"]))
    ns = alert.namespace
    assert json.loads(executor.run("list_pods", {"namespace": ns}))
    assert json.loads(executor.run("get_events", {"namespace": ns}))
    assert scenario["expect"]["root_cause_keywords"]
