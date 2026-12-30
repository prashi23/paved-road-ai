# SLOs, alerts and game days

Every service made with `paved new` starts with two SLOs, measured over 30 days:

| SLI | Target | Error budget |
|---|---|---|
| Requests that do not return 5xx | 99.5% | 0.5%, or 3.6 hours of full outage |
| Requests that finish within 500 ms | 99% | 1% |

These are starting points. A team should change them once it knows what its users need.

## Alerts

Alerts fire on **burn rate**: how many times faster than sustainable the budget is being spent. Each needs a long window (is it serious?) and a short one (is it still happening?).

| Alert | Burn rate | Windows | Action |
|---|---|---|---|
| `ErrorBudgetBurnFast` | 14.4x | 1 h and 5 min | Page |
| `ErrorBudgetBurnSlow` | 6x | 6 h and 30 min | Ticket |

They replace two fixed thresholds: 5% errors for 2 minutes, and p95 above 1 s. Those paged for short blips that barely touched the budget, and never fired for a steady 4% error rate that would use up the month in four days.

**The cost of this choice is speed.** The page waits until about 2% of the budget is gone. After a healthy hour, that takes about 9 minutes at 50% errors and about 4 at 100%. A service that cannot wait that long needs a tighter SLO or an extra alert for total outages.

**Known limits**
- The numbers come from the service itself. If no pod answers, nothing is counted, so a full outage is invisible to these alerts. The game day measures from the user's side to show that gap. A production setup needs load balancer metrics or a probe.
- With very little traffic, a few errors are enough to page.
- Prometheus keeps 2 days of data here, so a 30-day budget report would need longer retention.

`make slo-test` checks the rules with `promtool`: what pages, what only raises a ticket, what stays quiet, and how long the page takes.

## Game day

`make gameday` sends steady traffic from inside the cluster and breaks the service on purpose:

| Drill | Target |
|---|---|
| Nothing broken | No failed requests |
| One pod deleted, five times | No failed requests |
| A node drained | No failed requests |
| Five healthy releases | All go out, with no failed requests |
| A release that fails half its requests | Rolled back by itself, with under 3 minutes of errors |

After an incident that spends more than 5% of the budget, write a [postmortem](postmortems/TEMPLATE.md).

Example: [the bad-release drill](postmortems/2026-12-30-bad-release-drill.md).
