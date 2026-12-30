SHELL := /bin/bash
CLUSTER := paved-road
NAME ?= demo
TEAM ?= platform
TAG ?= dev

.PHONY: help tools-check cluster bootstrap agent-secret agent-image demo-service build-service \
        deploy-local break gameday slo-test reports test lint policy-test evals down \
        ui-demo demo-reports static-demo

help:  ## show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

tools-check:  ## check local prerequisites
	@for t in docker kind kubectl helm uv; do \
	  command -v $$t >/dev/null && echo "ok      $$t" || echo "MISSING $$t  (brew install $$t)"; done
	@docker info >/dev/null 2>&1 && echo "ok      docker daemon" || echo "MISSING docker daemon (start Docker / Rancher Desktop)"

cluster:  ## create the kind cluster
	kind create cluster --config platform/kind/cluster.yaml

bootstrap: agent-image  ## install Argo CD, Kyverno, Prometheus and the agent
	./platform/bootstrap.sh

agent-secret:  ## store ANTHROPIC_API_KEY (and optional SLACK_WEBHOOK_URL) in the cluster
	@test -n "$$ANTHROPIC_API_KEY" || (echo "export ANTHROPIC_API_KEY first" && exit 1)
	kubectl -n triage-agent create secret generic anthropic \
	  --from-literal=api-key="$$ANTHROPIC_API_KEY" \
	  $${SLACK_WEBHOOK_URL:+--from-literal=slack-webhook-url="$$SLACK_WEBHOOK_URL"} \
	  --dry-run=client -o yaml | kubectl apply -f -
	kubectl -n triage-agent rollout restart deploy/triage-agent

agent-image:  ## build the agent image and load it into kind
	docker build -t paved-road/triage-agent:$(TAG) agent
	kind load docker-image paved-road/triage-agent:$(TAG) --name $(CLUSTER)

demo-service:  ## scaffold the demo service, build it and deploy it
	@test -d services/$(NAME) || ./scaffolder/paved.py new $(NAME) --team $(TEAM)
	$(MAKE) build-service deploy-local NAME=$(NAME)

build-service:  ## build a service image and load it into kind (NAME=...)
	docker build -t paved-road/$(NAME):$(TAG) services/$(NAME)
	kind load docker-image paved-road/$(NAME):$(TAG) --name $(CLUSTER)

deploy-local:  ## apply a service without Argo CD (before your repo is on GitHub)
	kubectl apply -k services/$(NAME)/k8s

break:  ## make the demo service return errors, so the agent has something to triage
	kubectl -n $(NAME) port-forward svc/$(NAME) 18080:80 >/dev/null 2>&1 & \
	  pf=$$!; sleep 2; \
	  curl -s -X POST "localhost:18080/chaos?error_rate=0.5"; echo; \
	  echo "generating traffic for 4 minutes..."; \
	  end=$$((SECONDS+240)); while [ $$SECONDS -lt $$end ]; do curl -s -o /dev/null localhost:18080/; sleep 0.2; done; \
	  kill $$pf
	@echo "ErrorBudgetBurnFast fires within minutes. Then run: make reports"

gameday:  ## break the service in four ways and measure what users see (about 80 minutes; see docs/slo.md)
	python3 gameday/gameday.py --service $(NAME) $(GAMEDAY_ARGS)

slo-test:  ## unit-test the SLO alert rules (needs promtool)
	cd agent && uv run python ../scaffolder/slo_test.py

reports:  ## show the agent's triage reports
	kubectl -n triage-agent port-forward svc/triage-agent 18081:80 >/dev/null 2>&1 & \
	  pf=$$!; sleep 2; curl -s localhost:18081/reports | python3 -m json.tool; kill $$pf

ui-demo:  ## incident viewer on http://localhost:8080 with recorded incidents (no cluster, no API key)
	cd agent && TRIAGE_DEMO=1 uv run uvicorn triage_agent.server:create_app --factory --host 127.0.0.1 --port 8080

demo-reports:  ## rebuild agent/demo/reports.json from the scenarios (scripted model, no API key)
	cd agent && uv run python demo/build_reports.py

static-demo:  ## write a server-less copy of the incident viewer to agent/dist/static-demo/
	cd agent && uv run python demo/build_static.py

test:  ## unit tests (no cluster, no API key)
	cd agent && uv run pytest -q
	cd agent && uv run pytest -q ../scaffolder ../gameday

lint:  ## ruff
	cd agent && uv run ruff check . ../scaffolder ../gameday

policy-test:  ## test Kyverno policies (needs the kyverno CLI)
	kyverno test policies/tests

evals:  ## run offline evals against the real model (costs a few cents)
	cd agent && uv run python evals/run_evals.py

down:  ## delete the kind cluster
	kind delete cluster --name $(CLUSTER)
