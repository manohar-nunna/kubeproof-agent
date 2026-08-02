PYTHON ?= python3
IMAGE ?= localhost/kubeproof-agent:dev
ASSESSMENT ?= unsafe-upgrade
NAMESPACE ?= kubeproof-e2e

.PHONY: test assess image e2e report

test:
	$(PYTHON) -m unittest discover -s tests -v

assess:
	$(PYTHON) -m kubeproof assess \
		--current examples/current-crd.json \
		--proposed examples/proposed-crd.json \
		--resources examples/resources.json \
		--fail-on never

image:
	podman build -t $(IMAGE) .

e2e:
	KUBEPROOF_IMAGE=$(IMAGE) ./scripts/e2e-current-cluster.sh

report:
	./scripts/show-report.sh $(ASSESSMENT) $(NAMESPACE)
