# A real run

From [this GitHub Actions run](https://github.com/prashi23/paved-road-ai/actions/runs/52542276721) on 2026-12-29: a three-node kind cluster with Argo CD, Kyverno, Prometheus and the triage agent installed by `make bootstrap`.

**A deployment that breaks platform policy is rejected** (`kubectl create deployment bad --image=nginx:latest`):

```
error: failed to create deployment: admission webhook "vpol.validate.kyverno.svc-fail-finegrained-require-non-root" denied the request: Policy require-non-root failed: Set runAsNonRoot: true in the pod securityContext, or in every container's securityContext.
```

**A broken service raises an alert** (`make break`, 50% errors), and Alertmanager delivers it to the agent, which answers `202`:

```json
[
  {
    "labels": {
      "alertname": "HighErrorRate",
      "namespace": "demo",
      "service": "demo",
      "severity": "warning"
    },
    "annotations": {
      "summary": "demo 5xx rate above 5% for 2 minutes"
    },
    "state": "firing",
    "activeAt": "2026-12-29T14:38:04.383546285Z",
    "value": "4.6529080675422135e-01"
  }
]
```

What it does not show: no model was called in this run, because it had no API key. Starting the `e2e` workflow by hand with the `ANTHROPIC_API_KEY` secret set also captures the report the model writes.
