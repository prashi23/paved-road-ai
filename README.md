# paved-road-ai

A small **internal developer platform** with an **AI on-call engineer** built in.

- **Paved road:** one command scaffolds a new service (container, Kubernetes manifests, metrics, alerts). Argo CD deploys it with GitOps, and Kyverno blocks anything that breaks platform policy.
- **Canary releases:** a new version gets a third of the traffic first, and is rolled back by itself if its requests fail.
- **SLOs by default:** every service starts with error-budget alerts, unit tests for those alerts and a runbook ([how they work](docs/slo.md)).
- **AI triage agent:** when an alert fires, Alertmanager calls the agent. The agent uses Claude with read-only tools (Prometheus queries, pod logs and events, Argo CD deploy history) to find the likely root cause. It posts a structured report with evidence and a suggested fix.

Everything runs locally on a `kind` cluster, at no cloud cost.

![Incident viewer](docs/screenshot.png)

```
 developer ──► paved new checkout --team payments
                    │  (renders template, adds Argo CD app)
                    ▼
               git push ──► GitHub Actions (tests, policy checks, image build)
                    │
                    ▼
   ┌──────────── kind cluster ─────────────────────────────────────┐
   │  Argo CD ──syncs──► services/*   ◄── Kyverno admission policies │
   │                         │ /metrics                              │
   │                         ▼                                       │
   │  Prometheus ──alert──► Alertmanager ──webhook──► triage-agent   │
   │       ▲                                             │  Claude   │
   │       └──── PromQL / pod logs / events / deploys ◄──┘  tool use │
   └─────────────────────────────────────────────────────────────────┘
                                                         │
                                                         ▼
                                           Slack / GET /reports (JSON)
```

## Repo layout

| Path | What it is |
|---|---|
| [`agent/`](agent/) | The AI triage agent (Python, FastAPI, Anthropic SDK), with unit tests and evals |
| [`scaffolder/`](scaffolder/) | `paved` CLI that creates new services from the template |
| [`templates/python-service/`](templates/python-service/) | The golden-path service template |
| [`platform/`](platform/) | kind cluster config, bootstrap script, Argo CD and monitoring config |
| [`policies/kyverno/`](policies/kyverno/) | Policy-as-code (Kyverno 1.20 `ValidatingPolicy`, CEL): resource limits, no `:latest`, non-root, owner label |
| [`apps/`](apps/) | Argo CD `Application` manifests (app-of-apps) |
| [`services/`](services/) | Services created by the scaffolder |
| [`gameday/`](gameday/) | Failure drills under load: pod delete, node drain, good and bad releases |
| [`docs/`](docs/) | Architecture and design notes |

## Quick start

Prerequisites: Docker, `kind`, `kubectl`, `helm`, `uv`.

```bash
make tools-check     # verify prerequisites
make cluster         # create the kind cluster
make bootstrap       # install Argo CD, Argo Rollouts, Kyverno, Prometheus stack, triage agent
make demo-service    # scaffold + deploy a sample service
make break           # make the sample service fail, then watch the agent triage it
make gameday         # break it on purpose and measure what users see
```

To see the incident viewer with recorded incidents, without a cluster or an API key:

```bash
make ui-demo         # then open http://localhost:8080
make static-demo     # or write a server-less copy to agent/dist/static-demo/
```

To run the agent's tests without a cluster or an API key:

```bash
make test
```

**Does it run?** Yes: see [a real run](docs/proof-run.md), or start the `e2e` workflow yourself. The agent solved both recorded incidents with an open model (Qwen 3.5 9b); [scores and misses](docs/proof-run.md#the-agent-with-a-real-model) are in the same file.

**Does it survive a bad release?** The first [game day](docs/slo.md#game-day) lost 5,414 requests to one. With canary releases the same drill lost 196. The [postmortem](docs/postmortems/2026-12-30-bad-release-drill.md) has the details.

## Configuration

The agent reads `ANTHROPIC_API_KEY` from a Kubernetes secret (`make agent-secret`). It never writes to the cluster: its RBAC role is read-only.

To use an open model instead of Claude, set `TRIAGE_MODEL=ollama/<name>`, and `OLLAMA_HOST` if [Ollama](https://ollama.com) is not on `127.0.0.1:11434`. No API key is needed.

## Roadmap

- [x] Triage agent with read-only tools and a structured report
- [x] Service template + scaffolder + Argo CD app-of-apps
- [x] Kyverno policies with CI tests
- [x] SLOs, burn-rate alerts and failure drills
- [ ] OpenTelemetry traces for each agent run
- [x] Run the evals in CI against recorded incidents
- [ ] Backstage software catalog + template
- [ ] Run on EKS (see the secure-landing-zone project)

## License

MIT
