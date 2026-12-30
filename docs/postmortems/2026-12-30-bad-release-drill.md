# Drill: a bad release reached every user for 9 minutes, 2026-12-30

**This was a planned game day on a test cluster with generated traffic. No real users were affected.**
**Status:** fixed and drilled again. **Error budget spent:** 2.1% of 30 days, if traffic were steady.

## Summary
A release that failed half its requests passed its health checks and replaced every healthy pod. The burn-rate alert fired after 8 min 51 s, and a scripted rollback ended the errors 35 s later. Releases now go through a canary that rolls itself back.

## Impact
5,414 of 11,720 requests failed over 9 min 27 s ([run](https://github.com/prashi23/paved-road-ai/actions/runs/52706310667)).

## Timeline
| Time (UTC) | Event |
|---|---|
| 08:56:00 | Bad release starts |
| 08:56:12 | First failed request |
| 09:05:03 | `ErrorBudgetBurnFast` fires; the script rolls back |
| 09:05:38 | Last failed request |

## Why it happened
- **The rollout asked the wrong question.** Readiness calls `/healthz`, which shows that a pod is up, not that requests succeed.
- **The alert was not slow by mistake.** It waits until about 2% of the budget is gone. That suits paging a person, but not guarding a release.

## What changed
| Action | Effect |
|---|---|
| Canary releases, judged by the canary pods' own error rate | Limits: a third of traffic, for about a minute |
| Policies also cover `Rollout` objects | Prevents canary releases from skipping the security rules |
| Pods keep serving for 5 s after shutdown starts | Prevents lost requests during releases |

## Did it work?
| Same bad release | Before | [First canary run](https://github.com/prashi23/paved-road-ai/actions/runs/52720987065) | [Second canary run](https://github.com/prashi23/paved-road-ai/actions/runs/52724718476) |
|---|---|---|---|
| Failed requests | 5,414 | 207 | 196 |
| Time with errors | 9 min 27 s | 58 s | 60 s |
| Budget spent | 2.1% | 0.08% | 0.075% |

The first canary run also lost 5 requests during a healthy release, in the second an old pod shut down. With the shutdown delay, five healthy releases in a row lost none of 12,180 requests.

## What this does not show
- One or two runs on a small test cluster, at 20 requests a second.
- The first run rolled back by script. A person would have been slower.
- The canary catches 5% errors or more. Smaller regressions and slow responses are left to the SLO alerts.
- A canary with no traffic pauses and needs a person.
