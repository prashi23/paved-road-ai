# Architecture and design decisions

## Goals

1. Show a realistic **golden path**: a developer creates a service, and the platform handles deploy, policy, metrics and alerts.
2. Show a **useful, safe AI agent**: it reads the same signals an on-call engineer would and explains what broke, but it cannot change anything.
3. Run on a laptop for free, with a clear path to EKS.

## Non-goals

- Auto-remediation. The agent suggests a fix; a human applies it. Letting an LLM write to production is the wrong first step.
- A full Backstage install (planned later; the scaffolder covers the same idea in a few hundred lines).

## Key decisions

| Decision | Choice | Why |
|---|---|---|
| Local cluster | kind | Free, runs in Docker, same Kubernetes API as EKS |
| GitOps | Argo CD app-of-apps | Industry default; `apps/` is the single source of truth |
| Releases | Argo Rollouts canary, judged by the canary pods' error rate | A readiness probe only shows that a pod is up. A [game day](slo.md#game-day) showed a bad release reaching every user that way. Plain replica weights avoid a service mesh, at the cost of a coarse split: one pod of three |
| Policy | Kyverno 1.20 `ValidatingPolicy` (CEL) | Policies are plain YAML with CEL rules, tested in CI with `kyverno test`, including edge cases (digests, registry ports, skipped platform namespaces) |
| Metrics/alerts | kube-prometheus-stack | Prometheus + Alertmanager; Alertmanager posts to the agent's webhook |
| Agent loop | Anthropic Messages API, hand-written tool loop | The loop runs inside the cluster next to the data. Owning the loop allows a read-only tool allowlist, a turn limit, per-call audit records and offline tests with a fake client |
| Model | `claude-opus-5-5`, effort `high` | Best accuracy for multi-step diagnosis; set by `TRIAGE_MODEL` / `TRIAGE_EFFORT` |
| Final answer | `submit_report` tool with a strict JSON schema | The report is always valid JSON that Slack, the UI and evals can use |
| Safety | Read-only RBAC + tool allowlist + log line caps | The agent cannot mutate the cluster even if a log line contains a prompt injection |

## Agent flow

1. Alertmanager sends `POST /alertmanager` with one or more alerts.
2. For each firing alert, the agent starts a triage run in the background.
3. Claude calls tools such as `query_prometheus`, `get_pod_logs`, `get_events` and `get_deploy_history`, often several in parallel.
4. Claude finishes by calling `submit_report` with a summary, root cause, confidence, evidence and next steps.
5. The report is stored (`GET /reports`) and, if `SLACK_WEBHOOK_URL` is set, posted to Slack.

Tool output is treated as untrusted data. The system prompt tells the model never to follow instructions found in logs or events, and the tools themselves cannot change anything.
