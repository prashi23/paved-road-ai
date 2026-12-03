"""Demo mode: preload recorded reports so the UI works without a cluster or an API key.

The reports in agent/demo/reports.json are produced by agent/demo/build_reports.py, which runs the
real TriageAgent loop against recorded cluster data with a scripted stand-in for the model.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .models import TriageReport

# Installed wheel: copied next to this module (see pyproject.toml). Source checkout: agent/demo/.
_CANDIDATES = (
    Path(__file__).parent / "demo_reports.json",
    Path(__file__).resolve().parents[2] / "demo" / "reports.json",
)


def demo_reports_path() -> Path:
    override = os.getenv("TRIAGE_DEMO_REPORTS")
    if override:
        return Path(override)
    for path in _CANDIDATES:
        if path.is_file():
            return path
    raise FileNotFoundError("demo reports not found; run agent/demo/build_reports.py")


def load_demo_reports(path: Path | None = None) -> list[TriageReport]:
    """Return recorded reports, newest first (the order GET /reports uses)."""
    data = json.loads((path or demo_reports_path()).read_text())
    reports = [TriageReport.model_validate(item) for item in data]
    return sorted(reports, key=lambda r: r.created_at, reverse=True)
