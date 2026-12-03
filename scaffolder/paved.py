#!/usr/bin/env python3
"""paved: create a new service on the paved road.

    ./scaffolder/paved.py new checkout --team payments

This renders templates/python-service into services/<name>/ and writes an Argo CD
Application to apps/<name>.yaml. Commit and push, and Argo CD deploys it.
Standard library only, so it runs anywhere Python 3.10+ is installed.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
RESERVED = {"default", "kube-system", "kube-public", "argocd", "monitoring", "kyverno", "triage-agent"}

APP_TEMPLATE = """\
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: {name}
  namespace: argocd
  labels:
    owner: {team}
spec:
  project: default
  source:
    repoURL: {repo_url}
    targetRevision: main
    path: services/{name}/k8s
  destination:
    server: https://kubernetes.default.svc
    namespace: {name}
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
      - CreateNamespace=true
"""


class ScaffoldError(Exception):
    pass


def validate_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise ScaffoldError(
            f"invalid name {name!r}: use 3-32 lowercase letters, digits or '-', starting with a letter"
        )
    if name in RESERVED:
        raise ScaffoldError(f"{name!r} is reserved for the platform")


def detect_repo_url(root: Path) -> str:
    try:
        url = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "https://github.com/YOUR_USER/paved-road-ai.git"
    if url.startswith("git@github.com:"):
        url = "https://github.com/" + url.removeprefix("git@github.com:")
    return url


def render(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def create_service(
    name: str, team: str, root: Path = ROOT, template: str = "python-service",
    image: str | None = None, repo_url: str | None = None,
) -> Path:
    validate_name(name)
    validate_name(team)
    src = root / "templates" / template
    if not src.is_dir():
        raise ScaffoldError(f"unknown template {template!r}")
    dest = root / "services" / name
    if dest.exists():
        raise ScaffoldError(f"services/{name} already exists")

    values = {"NAME": name, "TEAM": team, "IMAGE": image or f"paved-road/{name}:dev"}
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for path in dest.rglob("*"):
        if path.is_file():
            path.write_text(render(path.read_text(), values))

    apps = root / "apps"
    apps.mkdir(exist_ok=True)
    (apps / f"{name}.yaml").write_text(
        APP_TEMPLATE.format(name=name, team=team, repo_url=repo_url or detect_repo_url(root))
    )
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="paved", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="create a new service")
    new.add_argument("name")
    new.add_argument("--team", required=True)
    new.add_argument("--template", default="python-service",
                     choices=sorted(p.name for p in TEMPLATES.iterdir() if p.is_dir()))
    new.add_argument("--image", help="container image (default paved-road/<name>:dev)")
    new.add_argument("--repo-url", help="git URL Argo CD syncs from (default: origin remote)")
    args = parser.parse_args(argv)

    try:
        dest = create_service(args.name, args.team, template=args.template,
                              image=args.image, repo_url=args.repo_url)
    except ScaffoldError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"created {dest.relative_to(ROOT)}/ and apps/{args.name}.yaml")
    print("next: make build-service NAME=" + args.name + "  then commit and push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
