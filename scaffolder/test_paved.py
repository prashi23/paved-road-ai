import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import paved  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(paved.TEMPLATES, tmp_path / "templates")
    return tmp_path


def test_creates_service_and_argo_app(repo):
    dest = paved.create_service("checkout", "payments", root=repo,
                                repo_url="https://github.com/me/paved-road-ai.git")

    deployment = (dest / "k8s" / "deployment.yaml").read_text()
    assert "name: checkout" in deployment
    assert "owner: payments" in deployment
    assert "image: paved-road/checkout:dev" in deployment
    assert "__" not in "".join(p.read_text() for p in dest.rglob("*") if p.is_file())

    app = (repo / "apps" / "checkout.yaml").read_text()
    assert "path: services/checkout/k8s" in app
    assert "repoURL: https://github.com/me/paved-road-ai.git" in app


@pytest.mark.parametrize("bad", ["Checkout", "a", "9lives", "has_underscore", "kube-system", "-x-"])
def test_rejects_bad_names(repo, bad):
    with pytest.raises(paved.ScaffoldError):
        paved.create_service(bad, "payments", root=repo, repo_url="x")


def test_refuses_to_overwrite(repo):
    paved.create_service("orders", "payments", root=repo, repo_url="x")
    with pytest.raises(paved.ScaffoldError, match="already exists"):
        paved.create_service("orders", "payments", root=repo, repo_url="x")
