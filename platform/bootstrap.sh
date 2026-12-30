#!/usr/bin/env bash
# Install the platform onto the current kube context: Argo CD, Argo Rollouts, Kyverno, Prometheus stack,
# the platform policies and the triage agent.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT

# Chart versions are pinned so a bootstrap today matches a bootstrap next month.
readonly ARGOCD_CHART_VERSION="7.7.11"
readonly KYVERNO_CHART_VERSION="3.10.0"   # Kyverno 1.20
readonly ROLLOUTS_CHART_VERSION="2.44.2"  # Argo Rollouts 1.11
readonly PROM_STACK_CHART_VERSION="67.4.0"

context="$(kubectl config current-context)"
if [[ "${context}" != "kind-paved-road" && "${ALLOW_ANY_CONTEXT:-}" != "true" ]]; then
  echo "Refusing to install into context '${context}'. Expected kind-paved-road." >&2
  echo "Set ALLOW_ANY_CONTEXT=true to override." >&2
  exit 1
fi

helm repo add argo https://argoproj.github.io/argo-helm >/dev/null
helm repo add kyverno https://kyverno.github.io/kyverno >/dev/null
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
helm repo update >/dev/null

echo "==> Prometheus + Alertmanager"
helm upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
  --version "${PROM_STACK_CHART_VERSION}" --namespace monitoring --create-namespace \
  --values "${ROOT}/platform/monitoring/values.yaml" --wait --timeout 10m

echo "==> Argo Rollouts"   # before the policies, which also cover Rollouts
helm upgrade --install argo-rollouts argo/argo-rollouts \
  --version "${ROLLOUTS_CHART_VERSION}" --namespace argo-rollouts --create-namespace --wait

echo "==> Kyverno"
helm upgrade --install kyverno kyverno/kyverno \
  --version "${KYVERNO_CHART_VERSION}" --namespace kyverno --create-namespace --wait
kubectl apply -f "${ROOT}/platform/kyverno/"
# Helm can return before Kyverno's webhook accepts connections, so retry for up to a minute.
for attempt in {1..12}; do
  kubectl apply -f "${ROOT}/policies/kyverno/" && break
  if [[ "${attempt}" == 12 ]]; then
    echo "Kyverno did not accept the policies" >&2
    exit 1
  fi
  sleep 5
done

echo "==> Argo CD"
helm upgrade --install argocd argo/argo-cd \
  --version "${ARGOCD_CHART_VERSION}" --namespace argocd --create-namespace \
  --values "${ROOT}/platform/argocd/values.yaml" --wait

if [[ -n "${REPO_URL:-}" ]]; then
  echo "==> Argo CD root app -> ${REPO_URL}"
  sed "s#REPO_URL#${REPO_URL}#" "${ROOT}/platform/argocd/root-app.yaml" | kubectl apply -f -
else
  echo "==> Skipping Argo CD root app (set REPO_URL=https://github.com/prashi23/paved-road-ai.git, or your fork)"
fi

echo "==> Triage agent"
kubectl apply -f "${ROOT}/agent/k8s/triage-agent.yaml"

echo
echo "Argo CD:    http://localhost:30080  (user: admin)"
echo "  password: kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"
echo "Prometheus: http://localhost:30090"
echo "Next: make agent-secret   (stores your Anthropic API key in the cluster)"
