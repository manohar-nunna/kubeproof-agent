# KubeProof

KubeProof checks a proposed Kubernetes CRD upgrade before it is applied.

It compares the installed and proposed schemas, validates existing custom
resources, and returns one of three results:

- `PASS`: no compatibility issue was found.
- `REVIEW`: the change needs an operator decision.
- `BLOCK`: the change can reject, strand, or prune existing data.

KubeProof is read-only for target CRDs and resources. It never applies the
proposed CRD.

## Why use it

Kubernetes can accept a CRD update that later rejects an existing object or
prunes a populated field. KubeProof checks the proposed schema against live
objects before the change reaches the cluster.

Typical uses:

- block an unsafe operator or Helm upgrade in CI
- review storage-version changes before a migration
- identify the exact objects that need remediation
- keep a JSON compatibility report with release artifacts

## Is this an AI agent?

KubeProof is a deterministic Kubernetes safety agent, not a generative-AI
system. The controller watches `ChangeAssessment` resources, collects evidence,
runs compatibility checks, and writes the result back to Kubernetes.

The term agent refers to that autonomous reconciliation loop. No model API,
prompt, or external inference service is required. This keeps release decisions
repeatable and auditable.

## Checks

- CRD identity, scope, kind, and plural changes
- storage and served version changes
- removal of versions in `status.storedVersions`
- required fields added without defaults
- populated fields removed from the schema
- type, enum, and constraint changes
- list and map topology changes
- conversion webhook configuration
- live custom resources against the proposed schema

## Local assessment

Requirements: Python 3.11 or later and PyYAML.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .

python -m kubeproof assess \
  --current examples/current-crd.json \
  --proposed examples/proposed-crd.json \
  --resources examples/resources.json
```

The report is printed immediately. Use JSON when the result is consumed by CI:

```bash
python -m kubeproof assess \
  --current examples/current-crd.json \
  --proposed examples/proposed-crd.json \
  --resources examples/resources.json \
  --format json \
  --fail-on never > kubeproof-report.json
```

Assess a CRD from the active cluster:

```bash
python -m kubeproof assess \
  --live widgets.example.com \
  --proposed proposed-crd.yaml
```

Exit codes:

| Code | Meaning |
| ---: | --- |
| `0` | Allowed result |
| `1` | Review result when `--fail-on review` is used |
| `2` | Blocked result |
| `3` | Input or collection error |

## Run in Kubernetes

Build and publish the image, then update the image in
`deploy/install.yaml`.

```bash
podman build -t ghcr.io/your-org/kubeproof-agent:v0.1.0 .
podman push ghcr.io/your-org/kubeproof-agent:v0.1.0

kubectl apply -f deploy/install.yaml
kubectl apply -f deploy/example-target-rbac.yaml
kubectl apply -f deploy/example-assessment.yaml
```

The controller writes its result to `status.report` on the
`ChangeAssessment` resource.

Show a readable report:

```bash
./scripts/show-report.sh widgets-v2 default
```

Save only the report as JSON:

```bash
./scripts/show-report.sh widgets-v2 default json \
  > kubeproof-report.json
```

The controller role cannot read arbitrary custom resources. Add a reader role
for each target API, using `deploy/example-target-rbac.yaml` as the template.

## End-to-end test

The test installs the controller and a sample CRD in the active context. It
creates two resources and checks both a safe and a breaking upgrade.

Load the local image into Minikube:

```bash
minikube start \
  --driver=podman \
  --container-runtime=containerd

podman build -t localhost/kubeproof-agent:e2e .
podman save --format oci-archive \
  -o /tmp/kubeproof-agent.tar \
  localhost/kubeproof-agent:e2e
minikube image load /tmp/kubeproof-agent.tar
```

Run the test:

```bash
KUBEPROOF_IMAGE=localhost/kubeproof-agent:e2e \
  ./scripts/e2e-current-cluster.sh
```

The script prints both reports and saves the blocked report to
`kubeproof-report.json`. Set `REPORT_FILE` to use another path.

## Example result

```text
KubeProof report: unsafe-upgrade
Verdict: BLOCK
Risk score: 70/100
Resources evaluated: 2

Findings:
- blocker FIELD_REMOVED
  Path: $.spec.legacyMode
  Resource: kubeproof-e2e/Widget/legacy-widget
- blocker REQUIRED_FIELD_ADDED
  Path: $.spec.size
  Resource: kubeproof-e2e/Widget/legacy-widget
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Current limits

- Structural OpenAPI checks do not cover the complete CEL validation engine.
- Conversion webhooks are inspected but are not executed.
- In-cluster collection uses the first served CRD version.
- The controller uses polling; a watch-based queue is planned.

The research and project comparison are in [LANDSCAPE.md](LANDSCAPE.md).
