#!/usr/bin/env python3
"""Game day: break a running service on purpose and measure what its users see.

    make demo-service && make gameday

Drills, under constant traffic:
  baseline     nothing is broken (checks the measurement itself)
  pod-delete   one pod is deleted
  node-drain   a node that runs the service is drained
  bad-release  a release that fails half its requests goes out; the burn-rate alert triggers a rollback

Writes results.json and results.md. The exit code is 1 if a drill misses its target.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
AVAILABILITY_TARGET = 0.995
WINDOW_S = 30 * 24 * 3600
SETTLE_S = 6          # the load generator prints a second about 4 s after it ends
DETECT_LIMIT_S = 600  # the fast-burn alert is built to need about 9 minutes at 50% errors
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
    }


class Cluster:
    def __init__(self, name: str, prometheus: str):
        self.name, self.prometheus = name, prometheus

    def kubectl(self, *args: str) -> str:
        done = subprocess.run(["kubectl", *args], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"kubectl {' '.join(args[:4])}: {done.stderr.strip()}")
        return done.stdout

    def pods(self) -> list[dict]:
        out = json.loads(self.kubectl("-n", self.name, "get", "pods", "-l", f"app={self.name}", "-o", "json"))
        return [p for p in out["items"] if not p["metadata"].get("deletionTimestamp")]

    def wait_ready(self) -> None:
        self.kubectl("-n", self.name, "rollout", "status", f"deploy/{self.name}", "--timeout=180s")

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

    def paging(self) -> bool:
        for attempt in range(10):   # one dropped connection must not end an 80-minute run
            try:
                with urllib.request.urlopen(f"{self.prometheus}/api/v1/alerts", timeout=5) as response:
                    alerts = json.load(response)["data"]["alerts"]
                break
            except OSError:
                if attempt == 9:
                    raise
                time.sleep(1)
        return any(a["state"] == "firing" and a["labels"].get("severity") == "page"
                   and a["labels"].get("service") == self.name for a in alerts)


def baseline(c: Cluster) -> dict:
    time.sleep(60)
    return {}


def pod_delete(c: Cluster) -> dict:
    c.kubectl("-n", c.name, "delete", "pod", c.pods()[0]["metadata"]["name"], "--wait=false")
    time.sleep(5)
    c.wait_ready()
    time.sleep(20)
    return {}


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


def bad_release(c: Cluster) -> dict:
    if c.paging():
        raise RuntimeError("an alert is already firing, so detection cannot be timed")
    released = time.time()
    c.kubectl("-n", c.name, "set", "env", f"deploy/{c.name}", "CHAOS_ERROR_RATE=0.5")
    alerted = None
    try:
        while time.time() - released < DETECT_LIMIT_S * 1.5:
            if c.paging():
                alerted = time.time()
                break
            time.sleep(2)
    finally:
        c.kubectl("-n", c.name, "rollout", "undo", f"deploy/{c.name}")
        c.wait_ready()
    time.sleep(20)
    return {"released": released, "alerted": alerted}


DRILLS = {
    "baseline": baseline,
    "pod-delete": pod_delete,
    "node-drain": node_drain,
    "bad-release": bad_release,
}


def judge(name: str, result: dict) -> list[str]:
    """Reasons the drill missed its target; empty means it passed."""
    if not result["requests"]:
        return ["no traffic was measured"]
    if name != "bad-release":
        return [f"{result['failed']} requests failed, target 0"] if result["failed"] else []
    if result["detect_s"] is None:
        return ["the alert never fired"]
    if result["detect_s"] > DETECT_LIMIT_S:
        return [f"alert took {result['detect_s']} s, target {DETECT_LIMIT_S} s"]
    return []


def timings(result: dict) -> dict:
    """Detection and recovery, counted from the first request that failed."""
    first, alerted = result["first_failure"], result["alerted"]
    return {
        "detect_s": round(alerted - first) if first and alerted else None,
        "rollback_s": round(result["last_failure"] - alerted) if first and alerted else None,
        "user_impact_s": result["last_failure"] - first + 1 if first else 0,
    }


def markdown(results: dict[str, dict], rps: int, warmup: int) -> str:
    lines = [f"Traffic: {rps} requests a second from inside the cluster, a new connection each time, "
             f"after {warmup // 60} minutes of healthy traffic.", "",
             "| Drill | Requests | Failed | 5xx | No response | Success | 30-day budget spent | Result |",
             "|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        success = f"{r['success_rate']:.2%}" if r["success_rate"] is not None else "n/a"
        verdict = "pass" if not r["missed"] else "**miss**: " + "; ".join(r["missed"])
        lines.append(f"| {name} | {r['requests']} | {r['failed']} | {r['http_5xx']} | {r['no_response']} "
                     f"| {success} | {r['budget_spent_pct']}% | {verdict} |")
    if "bad-release" in results:
        r = results["bad-release"]
        lines += ["", f"Bad release: alert {r['detect_s']} s after the first failed request, last failed "
                      f"request {r['rollback_s']} s after the alert, {r['user_impact_s']} s of user impact "
                      "in total. The script rolls back the moment the alert fires; a person would be slower."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", default="demo")
    parser.add_argument("--rps", type=int, default=20)
    parser.add_argument("--prometheus", default="http://localhost:30090")
    parser.add_argument("--out", type=Path, default=Path("proof"))
    parser.add_argument("--warmup", type=int, default=3600,
                        help="seconds of healthy traffic first. The alert looks back an hour, so with less "
                             "than 3600 it fires sooner than it would on a real service")
    parser.add_argument("--drill", action="append", choices=DRILLS, help="run only this drill (repeatable)")
    args = parser.parse_args()

    cluster = Cluster(args.service, args.prometheus)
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
            if name == "bad-release":
                result |= timings(result)
            result["missed"] = judge(name, result)
            results[name] = result
            print(json.dumps(result), flush=True)
    finally:
        cluster.stop_load()
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
        (args.out / "results.md").write_text(markdown(results, args.rps, args.warmup))
    print("\n" + (args.out / "results.md").read_text())
    return 1 if any(r["missed"] for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
