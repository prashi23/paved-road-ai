"""Offline evals: replay recorded incidents against the real model and score the reports.

Each scenario in scenarios/ holds an alert, the cluster data the tools will return, and
keywords the root cause must mention. Tools are served from recorded data, so no cluster
is needed. By default this calls the Claude API and costs money (roughly a few cents per
scenario). To run it for free on an open model served by Ollama, set TRIAGE_MODEL:

    uv run python evals/run_evals.py
    TRIAGE_MODEL=ollama/qwen3.5:9b uv run python evals/run_evals.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from triage_agent.agent import TriageAgent
from triage_agent.config import Settings
from triage_agent.models import Alert
from triage_agent.ollama import client_for
from triage_agent.tools import RecordedBackend, ToolExecutor

HERE = Path(__file__).parent


def score(report, expect: dict) -> dict:
    text = f"{report.root_cause} {report.summary}".lower()
    hits = [k for k in expect["root_cause_keywords"] if k.lower() in text]
    used = {c.name for c in report.tool_calls}
    missing_tools = [t for t in expect.get("must_call", []) if t not in used]
    full = f"{text} {' '.join(report.next_steps)}".lower()
    forbidden = [k for k in expect.get("forbidden_keywords", []) if k.lower() in full]
    passed = (len(hits) == len(expect["root_cause_keywords"]) and not missing_tools
              and not forbidden and report.stop == "report_submitted")
    return {"passed": passed, "keyword_hits": hits, "missing_tools": missing_tools,
            "forbidden_hits": forbidden,
            "confidence": report.confidence.value, "tool_calls": len(report.tool_calls)}


def main() -> int:
    settings = Settings.from_env()
    client = client_for(settings.model)
    print(f"model: {settings.model}\n")
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    results = {}
    for path in sorted((HERE / "scenarios").glob("*.json")):
        scenario = json.loads(path.read_text())
        agent = TriageAgent(client, ToolExecutor(RecordedBackend(scenario["cluster"])), settings)
        started = time.monotonic()
        report = agent.triage(Alert(**scenario["alert"]))
        seconds = round(time.monotonic() - started)
        results[path.stem] = score(report, scenario["expect"])
        (out_dir / f"{path.stem}.json").write_text(report.model_dump_json(indent=2))
        status = "PASS" if results[path.stem]["passed"] else "FAIL"
        print(f"{status}  {path.stem}  {seconds}s  {results[path.stem]}", flush=True)
    passed = sum(r["passed"] for r in results.values())
    print(f"\n{passed}/{len(results)} scenarios passed")
    (out_dir / "summary.json").write_text(json.dumps(results, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
