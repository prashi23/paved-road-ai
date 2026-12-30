# __NAME__ runbook

Owner: __TEAM__. SLOs: 99.5% of requests succeed, 99% finish within 500 ms, over 30 days.

## ErrorBudgetBurnFast (page)

1. **Did a release just go out?** `kubectl argo rollouts get rollout __NAME__ -n __NAME__`
   A bad canary is aborted by itself. If a release is still in progress, stop it: `kubectl argo rollouts abort __NAME__ -n __NAME__`.
   If it is fully out and errors began with it, roll back first and investigate later: revert the commit when Argo CD
   manages the service (it would undo a manual change), or run `kubectl argo rollouts undo __NAME__ -n __NAME__`.
2. **Are the pods healthy?** `kubectl -n __NAME__ get pods -o wide` and `kubectl -n __NAME__ get events --sort-by=.lastTimestamp`
   Restarts with `OOMKilled` mean a memory problem. All pods on one node means a node problem can take the service down.
3. **What is failing?** `kubectl -n __NAME__ logs -l app=__NAME__ --since=15m`
4. **Is it over?** `slo:burn_rate:5m{service="__NAME__"}` in Prometheus should fall below 1.

The triage agent's report (`make reports`) is a starting point, not a conclusion. Check its evidence.

## ErrorBudgetBurnSlow (ticket)

Nobody needs waking. Find the cause this week, before the budget runs out.

## A release is stuck

- **Paused:** the canary got no traffic, so there was nothing to judge. Send some, or check it by hand, then run
  `kubectl argo rollouts promote __NAME__ -n __NAME__`.
- **Degraded, "aborted":** the canary failed and users are back on the old version. Fix or revert the commit.

## Afterwards

Write a postmortem if an incident spent more than 5% of the 30-day budget: `docs/postmortems/TEMPLATE.md`.
