# __NAME__ runbook

Owner: __TEAM__. SLOs: 99.5% of requests succeed, 99% finish within 500 ms, over 30 days.

## ErrorBudgetBurnFast (page)

1. **Did a release just go out?** `kubectl -n __NAME__ rollout history deploy/__NAME__`
   If errors began with it, roll back first and investigate later: `kubectl -n __NAME__ rollout undo deploy/__NAME__`.
   When Argo CD manages the service, revert the commit instead, or it will put the bad version back.
2. **Are the pods healthy?** `kubectl -n __NAME__ get pods -o wide` and `kubectl -n __NAME__ get events --sort-by=.lastTimestamp`
   Restarts with `OOMKilled` mean a memory problem. All pods on one node means a node problem can take the service down.
3. **What is failing?** `kubectl -n __NAME__ logs deploy/__NAME__ --since=15m`
4. **Is it over?** `slo:burn_rate:5m{service="__NAME__"}` in Prometheus should fall below 1.

The triage agent's report (`make reports`) is a starting point, not a conclusion. Check its evidence.

## ErrorBudgetBurnSlow (ticket)

Nobody needs waking. Find the cause this week, before the budget runs out.

## Afterwards

Write a postmortem if an incident spent more than 5% of the 30-day budget: `docs/postmortems/TEMPLATE.md`.
