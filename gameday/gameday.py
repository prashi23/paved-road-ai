#!/usr/bin/env python3
"""Game day: break a running service on purpose and measure what its users see.

    make demo-service && make gameday

Drills, under constant traffic:
  baseline     nothing is broken (checks the measurement itself)
  pod-delete   one pod is deleted, five times over
  node-drain   a node that runs the service is drained
  good-release five healthy releases go out, one after another (a gate that blocks everything
               would be useless)
  bad-release  a release that fails half its requests goes out; the canary check must stop it

Writes results.json, results.md and load.jsonl (every second of traffic).
The exit code is 1 if a drill misses its target.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
AVAILABILITY_TARGET = 0.995
WINDOW_S = 30 * 24 * 3600
SETTLE_S = 6          # the load generator prints a second about 4 s after it ends
IMPACT_LIMIT_S = 180  # from the first failed request of a bad release to the last
POD_DELETES = 5
GOOD_RELEASES = 5
BAD = ("http_5xx", "http_other", "no_response")


def summarise(rows: list[dict], start: float, end: float) -> dict:
    """What users saw between start and end."""
    window = [r for r in rows if start <= r["t"] < end]
    total = sum(v for r in window for k, v in r.items() if k != "t")
    failed = sum(r.get(k, 0) for r in window for k in BAD)
    bad_seconds = [r["t"] for r in window if any(r.get(k) for k in BAD)]
    # Share of the 30-day budget, if traffic had been this steady for the whole 30 days.
    budget = (failed / total) * (end - start) / WINDOW_S / (1 - AVAILABILITY_TARGET) if total else 0.0
    return {
        "requests": total,
        "failed": failed,
        "http_5xx": sum(r.get("http_5xx", 0) for r in window),
        "no_response": sum(r.get("no_response", 0) for r in window),
        "slow": sum(r.get("slow", 0) for r in window),
        "success_rate": round(1 - failed / total, 5) if total else None,
        "budget_spent_pct": round(budget * 100, 3),
        "first_failure": min(bad_seconds, default=None),
        "last_failure": max(bad_seconds, default=None),
        "user_impact_s": max(bad_seconds) - min(bad_seconds) + 1 if bad_seconds else 0,
    }


def healthy(rollout: dict) -> bool:
    """The newest version is fully out and every replica is available."""
    status = rollout.get("status", {})
    return (status.get("phase") == "Healthy"
            and str(status.get("observedGeneration")) == str(rollout["metadata"]["generation"])
            and status.get("availableReplicas") == rollout["spec"]["replicas"])


def aborted(rollout: dict) -> bool:
    """The newest version was rejected and only the old one is still running."""
    status = rollout.get("status", {})
    return (bool(status.get("abort")) and not status.get("updatedReplicas")
            and status.get("availableReplicas") == rollout["spec"]["replicas"])


class Cluster:
    def __init__(self, name: str):
        self.name = name

    def kubectl(self, *args: str) -> str:
        done = subprocess.run(["kubectl", *args], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"kubectl {' '.join(args[:4])}: {done.stderr.strip()}")
        return done.stdout

    def pods(self) -> list[dict]:
        out = json.loads(self.kubectl("-n", self.name, "get", "pods", "-l", f"app={self.name}", "-o", "json"))
        return [p for p in out["items"] if not p["metadata"].get("deletionTimestamp")]

    def rollout(self) -> dict:
        return json.loads(self.kubectl("-n", self.name, "get", "rollout", self.name, "-o", "json"))

    def wait_for(self, what: str, check: Callable[[dict], bool], timeout: int = 300) -> None:
        deadline = time.time() + timeout
        while not check(rollout := self.rollout()):
            if time.time() > deadline:
                status = rollout.get("status", {})
                raise RuntimeError(f"not {what} after {timeout} s: "
                                   f"{status.get('phase')} {status.get('message', '')}")
            time.sleep(2)

    def wait_ready(self) -> None:
        self.wait_for("healthy", healthy)

    def release(self, **env: str) -> None:
        """Ship a new version that differs from the current one only in its environment."""
        current = {"CHAOS_ENABLED": "true", **env}
        patch = [{"op": "replace", "path": "/spec/template/spec/containers/0/env",
                  "value": [{"name": k, "value": v} for k, v in current.items()]}]
        self.kubectl("-n", self.name, "patch", "rollout", self.name, "--type=json",
                     "-p", json.dumps(patch))

    def start_load(self, rps: int) -> None:
        self.stop_load()
        image = self.pods()[0]["spec"]["containers"][0]["image"]
        self.kubectl("-n", self.name, "run", "loadgen", f"--image={image}",
                     "--image-pull-policy=IfNotPresent", "--restart=Never", "--command", "--",
                     "python", "-c", (HERE / "loadgen.py").read_text(),
                     f"{self.name}.{self.name}.svc", "80", str(rps))
        self.kubectl("-n", self.name, "wait", "--for=condition=Ready", "pod/loadgen", "--timeout=60s")

    def stop_load(self) -> None:
        self.kubectl("-n", self.name, "delete", "pod", "loadgen", "--ignore-not-found", "--grace-period=1")

    def load_rows(self) -> list[dict]:
        return [json.loads(line) for line in self.kubectl("-n", self.name, "logs", "loadgen").splitlines()]


def baseline(c: Cluster) -> dict:
    time.sleep(60)
    return {}


def pod_delete(c: Cluster) -> dict:
    # Losing requests here depends on timing, so one clean try would prove little.
    for _ in range(POD_DELETES):
        c.kubectl("-n", c.name, "delete", "pod", c.pods()[0]["metadata"]["name"], "--wait=false")
        time.sleep(5)
        c.wait_ready()
        time.sleep(10)
    return {"deletes": POD_DELETES}


def node_drain(c: Cluster) -> dict:
    nodes = [p["spec"]["nodeName"] for p in c.pods()]
    node = max(set(nodes), key=nodes.count)
    try:
        c.kubectl("drain", node, f"--pod-selector=app={c.name}", "--ignore-daemonsets", "--timeout=180s")
        c.wait_ready()
        time.sleep(20)
    finally:
        c.kubectl("uncordon", node)
    return {"pods_on_node": nodes.count(node), "pods": len(nodes)}


def good_release(c: Cluster) -> dict:
    for number in range(1, GOOD_RELEASES + 1):
        c.release(DRILL=f"good-release-{number}")
        c.wait_ready()
        time.sleep(10)
    return {"releases": GOOD_RELEASES}


def bad_release(c: Cluster) -> dict:
    c.release(DRILL="bad-release", CHAOS_ERROR_RATE="0.5")
    try:
        c.wait_for("rolled back", aborted)
        message = c.rollout()["status"].get("message", "")
        time.sleep(20)
    finally:
        c.release(DRILL=f"good-release-{GOOD_RELEASES}")   # what reverting the commit would do
        c.wait_ready()
    return {"abort_reason": message}


DRILLS = {
    "baseline": baseline,
    "pod-delete": pod_delete,
    "node-drain": node_drain,
    "good-release": good_release,
    "bad-release": bad_release,
}


def judge(name: str, result: dict) -> list[str]:
    """Reasons the drill missed its target; empty means it passed."""
    if not result["requests"]:
        return ["no traffic was measured"]
    if name != "bad-release":
        return [f"{result['failed']} requests failed, target 0"] if result["failed"] else []
    if not result["failed"]:
        return ["the bad release never reached users, so nothing was tested"]
    if result["user_impact_s"] > IMPACT_LIMIT_S:
        return [f"users saw errors for {result['user_impact_s']} s, target {IMPACT_LIMIT_S} s"]
    return []


def markdown(results: dict[str, dict], rps: int, warmup: int) -> str:
    lines = [f"Traffic: {rps} requests a second from inside the cluster, a new connection each time, "
             f"after {warmup} s of healthy traffic.", "",
             "| Drill | Requests | Failed | 5xx | No response | Success | 30-day budget spent | Result |",
             "|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        success = f"{r['success_rate']:.2%}" if r["success_rate"] is not None else "n/a"
        verdict = "pass" if not r["missed"] else "**miss**: " + "; ".join(r["missed"])
        lines.append(f"| {name} | {r['requests']} | {r['failed']} | {r['http_5xx']} | {r['no_response']} "
                     f"| {success} | {r['budget_spent_pct']}% | {verdict} |")
    if "bad-release" in results:
        r = results["bad-release"]
        lines += ["", f"Bad release: users saw errors for {r['user_impact_s']} s before the canary check "
                      "removed it. No person and no script stepped in."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", default="demo")
    parser.add_argument("--rps", type=int, default=20)
    parser.add_argument("--out", type=Path, default=Path("proof"))
    parser.add_argument("--warmup", type=int, default=60, help="seconds of healthy traffic first")
    parser.add_argument("--drill", action="append", choices=DRILLS, help="run only this drill (repeatable)")
    args = parser.parse_args()

    cluster = Cluster(args.service)
    cluster.wait_ready()
    cluster.start_load(args.rps)
    results = {}
    try:
        print(f"==> {args.warmup} s of healthy traffic", flush=True)
        time.sleep(max(10, args.warmup))
        for name in args.drill or DRILLS:
            print(f"==> {name}", flush=True)
            start = time.time()
            extra = DRILLS[name](cluster)
            end = time.time()
            time.sleep(SETTLE_S)
            result = {**summarise(cluster.load_rows(), start, end), **extra}
            result["missed"] = judge(name, result)
            results[name] = result
            print(json.dumps(result), flush=True)
    finally:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "load.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cluster.load_rows()))
        cluster.stop_load()
        (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
        (args.out / "results.md").write_text(markdown(results, args.rps, args.warmup))
    print("\n" + (args.out / "results.md").read_text())
    return 1 if any(r["missed"] for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
