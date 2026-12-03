"""Format reports for humans and post them to Slack."""

from __future__ import annotations

import httpx

from .models import TriageReport

ICONS = {"high": ":large_green_circle:", "medium": ":large_yellow_circle:", "low": ":red_circle:"}


def to_markdown(report: TriageReport) -> str:
    lines = [
        f"*{report.alert}* - triage ({report.confidence.value} confidence)",
        report.summary,
        "",
        f"*Root cause:* {report.root_cause}",
        "*Evidence:*",
        *[f"- `{e.source}`: {e.detail}" for e in report.evidence],
        "*Next steps:*",
        *[f"{n}. {step}" for n, step in enumerate(report.next_steps, 1)],
    ]
    return "\n".join(lines)


def post_to_slack(webhook_url: str, report: TriageReport) -> None:
    icon = ICONS.get(report.confidence.value, "")
    httpx.post(webhook_url, json={"text": f"{icon} {to_markdown(report)}"}, timeout=10.0)
