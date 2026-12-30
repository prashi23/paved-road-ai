"""Read-only tools the agent can call, and the backends that serve them.

Every tool here only reads. The agent's Kubernetes RBAC role is read-only too,
so even a prompt injection hidden in a log line cannot change the cluster.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx

MAX_TOOL_OUTPUT_CHARS = 20_000


class ToolError(Exception):
    """A tool failed in a way the model should see and can recover from."""


class ClusterBackend(Protocol):
    """Where tool data comes from: a live cluster, or recorded data in tests and evals."""

    def query_prometheus(self, query: str, range_minutes: int) -> Any: ...
    def list_pods(self, namespace: str) -> Any: ...
    def get_pod_logs(self, namespace: str, pod: str, previous: bool, tail_lines: int) -> str: ...
    def get_events(self, namespace: str) -> Any: ...
    def describe_deployment(self, namespace: str, name: str) -> Any: ...
    def get_deploy_history(self, app: str) -> Any: ...


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


NAMESPACE = {"type": "string", "description": "Kubernetes namespace"}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "query_prometheus",
        "description": (
            "Run a PromQL query. Use range_minutes=0 for the current value, or a number of "
            "minutes (max 180) to get a time series, e.g. to see when error rates started rising."
        ),
        "strict": True,
        "input_schema": _schema(
            {
                "query": {"type": "string", "description": "PromQL expression"},
                "range_minutes": {"type": "integer", "description": "0 for instant query"},
            }
        ),
    },
    {
        "name": "list_pods",
        "description": "List pods in a namespace with phase, readiness, restart count and image.",
        "strict": True,
        "input_schema": _schema({"namespace": NAMESPACE}),
    },
    {
        "name": "get_pod_logs",
        "description": (
            "Get the last lines of a pod's logs. Set previous=true to read the logs of the "
            "container's last crashed run (useful for CrashLoopBackOff)."
        ),
        "strict": True,
        "input_schema": _schema(
            {
                "namespace": NAMESPACE,
                "pod": {"type": "string"},
                "previous": {"type": "boolean"},
                "tail_lines": {"type": "integer", "description": "1-200"},
            }
        ),
    },
    {
        "name": "get_events",
        "description": "Recent Kubernetes events in a namespace (OOMKilled, BackOff, FailedScheduling...).",
        "strict": True,
        "input_schema": _schema({"namespace": NAMESPACE}),
    },
    {
        "name": "describe_deployment",
        "description": (
            "A deployment's (or canary rollout's) replicas, image, resource limits, env var names "
            "and conditions."
        ),
        "strict": True,
        "input_schema": _schema({"namespace": NAMESPACE, "name": {"type": "string"}}),
    },
    {
        "name": "get_deploy_history",
        "description": (
            "Argo CD sync history for an application: recent revisions and when they were "
            "deployed. Use it to check whether a deploy lines up with when the problem started."
        ),
        "strict": True,
        "input_schema": _schema({"app": {"type": "string", "description": "Argo CD app name"}}),
    },
]

SUBMIT_REPORT_TOOL: dict[str, Any] = {
    "name": "submit_report",
    "description": (
        "Submit the final triage report. Call this exactly once, when you are done investigating."
    ),
    "strict": True,
    "input_schema": _schema(
        {
            "summary": {"type": "string", "description": "One or two sentences for on-call"},
            "root_cause": {"type": "string"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "evidence": {
                "type": "array",
                "items": _schema({"source": {"type": "string"}, "detail": {"type": "string"}}),
            },
            "next_steps": {"type": "array", "items": {"type": "string"}},
        }
    ),
}

READ_ONLY_TOOL_NAMES = frozenset(t["name"] for t in TOOL_DEFINITIONS)


class ToolExecutor:
    """Runs a tool call by name against a backend and returns text for the model."""

    def __init__(self, backend: ClusterBackend, max_log_lines: int = 200) -> None:
        self.backend = backend
        self.max_log_lines = max_log_lines

    def run(self, name: str, tool_input: dict[str, Any]) -> str:
        if name not in READ_ONLY_TOOL_NAMES:
            raise ToolError(f"Unknown tool: {name}")
        try:
            result = self._dispatch(name, tool_input)
        except ToolError:
            raise
        except Exception as exc:  # backend failures become model-visible errors
            raise ToolError(f"{name} failed: {type(exc).__name__}: {exc}") from exc
        text = result if isinstance(result, str) else json.dumps(result, indent=1, default=str)
        if len(text) > MAX_TOOL_OUTPUT_CHARS:
            dropped = len(text) - MAX_TOOL_OUTPUT_CHARS
            text = text[:MAX_TOOL_OUTPUT_CHARS] + f"\n[output cut: {dropped} more characters]"
        return text

    def _dispatch(self, name: str, i: dict[str, Any]) -> Any:
        b = self.backend
        match name:
            case "query_prometheus":
                minutes = max(0, min(int(i["range_minutes"]), 180))
                return b.query_prometheus(i["query"], minutes)
            case "list_pods":
                return b.list_pods(i["namespace"])
            case "get_pod_logs":
                lines = max(1, min(int(i["tail_lines"]), self.max_log_lines))
                return b.get_pod_logs(i["namespace"], i["pod"], bool(i["previous"]), lines)
            case "get_events":
                return b.get_events(i["namespace"])
            case "describe_deployment":
                return b.describe_deployment(i["namespace"], i["name"])
            case "get_deploy_history":
                return b.get_deploy_history(i["app"])
        raise ToolError(f"Unknown tool: {name}")


class RecordedBackend:
    """Serves canned data. Used by unit tests and offline evals."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def _get(self, *keys: str) -> Any:
        node: Any = self.data
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                raise ToolError(f"No data for {'/'.join(keys)}")
            node = node[key]
        return node

    def query_prometheus(self, query: str, range_minutes: int) -> Any:
        queries = self.data.get("prometheus", {})
        for pattern, value in queries.items():
            if pattern in query:
                return value
        return {"resultType": "vector", "result": []}

    def list_pods(self, namespace: str) -> Any:
        return self._get("pods", namespace)

    def get_pod_logs(self, namespace: str, pod: str, previous: bool, tail_lines: int) -> str:
        key = "previous_logs" if previous else "logs"
        lines = str(self._get(key, namespace, pod)).splitlines()
        return "\n".join(lines[-tail_lines:])

    def get_events(self, namespace: str) -> Any:
        return self._get("events", namespace)

    def describe_deployment(self, namespace: str, name: str) -> Any:
        return self._get("deployments", namespace, name)

    def get_deploy_history(self, app: str) -> Any:
        return self._get("deploy_history", app)


def describe_rollout(obj: dict[str, Any]) -> dict[str, Any]:
    """An Argo Rollout in the same shape as a deployment, plus where its canary stands."""
    spec, status = obj["spec"], obj.get("status", {})
    return {
        "replicas": {"desired": spec.get("replicas"), "ready": status.get("readyReplicas"),
                     "updated": status.get("updatedReplicas")},
        "canary": {"phase": status.get("phase"), "message": status.get("message"),
                   "aborted": status.get("abort", False), "stable_hash": status.get("stableRS"),
                   "newest_hash": status.get("currentPodHash")},
        "containers": [
            {
                "name": c["name"],
                "image": c["image"],
                "resources": c.get("resources"),
                # names only: never send env values (they may hold secrets)
                "env_names": [e["name"] for e in c.get("env", [])],
            }
            for c in spec["template"]["spec"]["containers"]
        ],
        "conditions": [
            {k: c.get(k) for k in ("type", "status", "reason", "message")}
            for c in status.get("conditions", [])
        ],
    }


class LiveBackend:
    """Reads from a real cluster (in-cluster config, or your kubeconfig) and Prometheus."""

    def __init__(self, prometheus_url: str, argocd_namespace: str = "argocd") -> None:
        from kubernetes import client, config

        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()
        self.core = client.CoreV1Api()
        self.apps = client.AppsV1Api()
        self.custom = client.CustomObjectsApi()
        self.http = httpx.Client(base_url=prometheus_url, timeout=15.0)
        self.argocd_namespace = argocd_namespace

    def query_prometheus(self, query: str, range_minutes: int) -> Any:
        if range_minutes == 0:
            resp = self.http.get("/api/v1/query", params={"query": query})
        else:
            import time

            end = time.time()
            step = max(15, range_minutes * 60 // 60)  # about 60 points
            resp = self.http.get(
                "/api/v1/query_range",
                params={"query": query, "start": end - range_minutes * 60, "end": end,
                        "step": step},
            )
        body = resp.json()
        if body.get("status") != "success":
            raise ToolError(f"Prometheus error: {body.get('error', resp.text[:500])}")
        return body["data"]

    def list_pods(self, namespace: str) -> Any:
        pods = self.core.list_namespaced_pod(namespace)
        out = []
        for p in pods.items:
            statuses = p.status.container_statuses or []
            out.append({
                "name": p.metadata.name,
                "phase": p.status.phase,
                "ready": all(s.ready for s in statuses) if statuses else False,
                "restarts": sum(s.restart_count for s in statuses),
                "waiting_reason": next(
                    (s.state.waiting.reason for s in statuses if s.state and s.state.waiting),
                    None,
                ),
                "last_terminated_reason": next(
                    (s.last_state.terminated.reason for s in statuses
                     if s.last_state and s.last_state.terminated),
                    None,
                ),
                "images": [c.image for c in p.spec.containers],
            })
        return out

    def get_pod_logs(self, namespace: str, pod: str, previous: bool, tail_lines: int) -> str:
        return self.core.read_namespaced_pod_log(
            pod, namespace, previous=previous, tail_lines=tail_lines
        )

    def get_events(self, namespace: str) -> Any:
        events = self.core.list_namespaced_event(namespace)
        items = sorted(
            events.items,
            key=lambda e: str(e.last_timestamp or e.event_time or e.metadata.creation_timestamp),
        )[-50:]
        return [
            {
                "time": str(e.last_timestamp or e.event_time),
                "type": e.type,
                "reason": e.reason,
                "object": f"{e.involved_object.kind}/{e.involved_object.name}",
                "message": e.message,
                "count": e.count,
            }
            for e in items
        ]

    def describe_deployment(self, namespace: str, name: str) -> Any:
        from kubernetes.client.exceptions import ApiException

        try:
            d = self.apps.read_namespaced_deployment(name, namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise
            return describe_rollout(self.custom.get_namespaced_custom_object(
                "argoproj.io", "v1alpha1", namespace, "rollouts", name))
        containers = d.spec.template.spec.containers
        return {
            "replicas": {"desired": d.spec.replicas, "ready": d.status.ready_replicas,
                         "updated": d.status.updated_replicas},
            "containers": [
                {
                    "name": c.name,
                    "image": c.image,
                    "resources": c.resources.to_dict() if c.resources else None,
                    # names only: never send env values (they may hold secrets)
                    "env_names": [e.name for e in (c.env or [])],
                }
                for c in containers
            ],
            "conditions": [
                {"type": c.type, "status": c.status, "reason": c.reason, "message": c.message}
                for c in (d.status.conditions or [])
            ],
        }

    def get_deploy_history(self, app: str) -> Any:
        obj = self.custom.get_namespaced_custom_object(
            "argoproj.io", "v1alpha1", self.argocd_namespace, "applications", app
        )
        status = obj.get("status", {})
        return {
            "sync": status.get("sync", {}),
            "health": status.get("health", {}),
            "history": status.get("history", [])[-10:],
        }
