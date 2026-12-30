"""Run promtool's unit tests on a service's alert rules: python slo_test.py [services/<name>]

Without an argument it tests the template. Needs promtool and PyYAML (the agent's environment has it).
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import paved
import yaml


def main() -> int:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else paved.TEMPLATES / "python-service"
    values = {"NAME": "sample", "TEAM": "platform"}
    with tempfile.TemporaryDirectory() as tmp:
        rule = yaml.safe_load(paved.render((source / "k8s/alerts.yaml").read_text(), values))
        Path(tmp, "rules.yaml").write_text(yaml.safe_dump(rule["spec"]))
        Path(tmp, "test.yaml").write_text(
            paved.render((source / "slo-tests/alerts_test.yaml").read_text(), values))
        for command in (["check", "rules", "rules.yaml"], ["test", "rules", "test.yaml"]):
            done = subprocess.run(["promtool", *command], cwd=tmp)
            if done.returncode:
                return done.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
