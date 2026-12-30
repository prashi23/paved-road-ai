import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import gameday  # noqa: E402
import loadgen  # noqa: E402


def test_summary_counts_only_the_drill_window():
    rows = [{"t": 99, "http_5xx": 20}, {"t": 100, "ok": 20}, {"t": 101, "ok": 15, "no_response": 5},
            {"t": 102, "ok": 19, "slow": 1}, {"t": 103, "http_5xx": 20}]
    got = gameday.summarise(rows, 100, 103)
    assert (got["requests"], got["failed"], got["no_response"], got["slow"]) == (60, 5, 5, 1)
    assert got["first_failure"] == got["last_failure"] == 101


def test_a_full_outage_of_3_6_hours_spends_the_whole_budget():
    # 0.5% of 30 days is 3.6 hours.
    rows = [{"t": t, "http_5xx": 1} for t in range(int(3.6 * 3600))]
    assert gameday.summarise(rows, 0, 3.6 * 3600)["budget_spent_pct"] == pytest.approx(100)


def test_impact_runs_from_the_first_failure_to_the_last():
    rows = [{"t": 10, "ok": 1}, {"t": 11, "http_5xx": 1}, {"t": 12, "ok": 1}, {"t": 15, "no_response": 1}]
    assert gameday.summarise(rows, 0, 20)["user_impact_s"] == 5


def rollout(phase="Healthy", generation=3, observed="3", available=2, **status):
    return {"metadata": {"generation": generation}, "spec": {"replicas": 2},
            "status": {"phase": phase, "observedGeneration": observed, "availableReplicas": available,
                       **status}}


def test_rollout_states():
    assert gameday.healthy(rollout())
    assert not gameday.healthy(rollout(observed="2"))   # the controller has not seen the change yet
    assert not gameday.healthy(rollout(available=1))
    assert gameday.aborted(rollout(phase="Degraded", abort=True))
    assert not gameday.aborted(rollout(phase="Degraded", abort=True, updatedReplicas=1, available=3))
    assert not gameday.aborted(rollout())


@pytest.mark.parametrize("name, result, ok", [
    ("pod-delete", {"requests": 100, "failed": 0}, True),
    ("pod-delete", {"requests": 100, "failed": 1}, False),
    ("good-release", {"requests": 100, "failed": 1}, False),
    ("baseline", {"requests": 0, "failed": 0}, False),
    ("bad-release", {"requests": 100, "failed": 10, "user_impact_s": 90}, True),
    ("bad-release", {"requests": 100, "failed": 40, "user_impact_s": 567}, False),
    ("bad-release", {"requests": 100, "failed": 0, "user_impact_s": 0}, False),
])
def test_targets(name, result, ok):
    assert (gameday.judge(name, result) == []) is ok


def test_load_generator_sees_errors_and_a_dead_server():
    class Handler(BaseHTTPRequestHandler):
        hits = 0

        def do_GET(self):
            Handler.hits += 1
            self.send_response(500 if Handler.hits % 2 else 200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    out = io.StringIO()
    loadgen.run("127.0.0.1", port, rps=20, seconds=1, out=out)
    server.shutdown()
    server.server_close()
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    assert 18 <= sum(v for r in rows for k, v in r.items() if k != "t") <= 22
    assert sum(r.get("http_5xx", 0) for r in rows) >= 9
    assert loadgen.request("127.0.0.1", port) == "no_response"
