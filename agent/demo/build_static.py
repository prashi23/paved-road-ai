"""Build a server-less copy of the incident viewer for static hosting (for example GitHub Pages).

Writes agent/dist/static-demo/ with the page, its assets, reports.json and meta.json. Every path in
the page is relative, so the folder works at any subpath. Run from agent/:

    uv run python demo/build_static.py [OUT_DIR]
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from triage_agent import __version__
from triage_agent.demo import load_demo_reports
from triage_agent.server import PAGE_HEADERS, STATIC_DIR

AGENT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUT = AGENT_DIR / "dist" / "static-demo"


def build(out: Path = DEFAULT_OUT) -> Path:
    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)
    for name in ("app.css", "app.js"):
        shutil.copy2(STATIC_DIR / name, out / "static" / name)

    html = (STATIC_DIR / "index.html").read_text()
    # Static hosts can't send headers, so carry the CSP in a meta tag (frame-ancestors is
    # ignored there) and tell the script to read the recorded files instead of the API.
    csp = PAGE_HEADERS["Content-Security-Policy"].replace("; frame-ancestors 'none'", "")
    html = html.replace('<html lang="en">', '<html lang="en" data-source="static">', 1)
    html = html.replace(
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n  <meta http-equiv="Content-Security-Policy" content="{csp}">\n'
        '  <meta name="referrer" content="no-referrer">',
        1,
    )
    if 'data-source="static"' not in html:
        raise SystemExit("index.html no longer starts with <html lang=\"en\">; update build_static.py")
    (out / "index.html").write_text(html)

    reports = [r.model_dump(mode="json") for r in load_demo_reports()]
    (out / "reports.json").write_text(json.dumps(reports, indent=2) + "\n")
    meta = {"demo": True, "mode": "static", "version": __version__}
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    (out / ".nojekyll").write_text("")
    return out


if __name__ == "__main__":
    target = build(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_OUT)
    print(f"wrote static demo to {target}")
