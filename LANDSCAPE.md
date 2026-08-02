# Kubernetes agent opportunity review

Research date: 2026-07-30

## Conclusion

The strongest buildable gap is a **proof-before-change agent**, starting with
CRD and operator upgrades.

The positioning is:

> Before a PR, Helm upgrade, operator upgrade, or cluster upgrade is allowed,
> prove it against live data and produce an auditable compatibility report.

This complements incident diagnosis tools with a deterministic release gate.
The decision engine stays cheap, testable, and reproducible. Optional tooling
can handle explanation and migration drafting.

No finite search can prove that an idea does not exist. The supportable claim
is narrower: this review did not find a mature public open-source project whose
main workflow combines proposed CRD schema analysis, validation of every live
custom resource, stored-version migration checks, conversion round-trip tests,
client-usage evidence, rollback rehearsal, and a signed proof artifact.

## Public project map

| Segment | Representative public projects | What they already do | Opportunity level |
|---|---|---|---|
| Agent runtime | [kagent](https://github.com/kagent-dev/kagent), [Dapr Agents](https://github.com/dapr/dapr-agents), [Agent Sandbox](https://github.com/kubernetes-sigs/agent-sandbox) | Run, connect, isolate, and observe agents on Kubernetes | Low; strong projects and communities |
| Kubernetes tool access | [kubernetes-mcp-server](https://github.com/containers/kubernetes-mcp-server) | Broad Kubernetes/OpenShift API tools over MCP | Low; generic access is not a product wedge |
| Diagnosis and RCA | [K8sGPT](https://github.com/k8sgpt-ai/k8sgpt), [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) | Scan, explain, investigate incidents, and find root causes | Low; crowded and mature |
| Guarded remediation | [ARBITER](https://github.com/pooyan/arbiter), [OnCallZero](https://oncallzero.com/), K8sGPT auto-remediation | Approval, bounded actions, evidence, rollback, or experimental auto-fix | Medium-low; important but filling quickly |
| API deprecation | [Pluto](https://github.com/FairwindsOps/pluto), [kubent](https://github.com/doitintl/kube-no-trouble) | Find deprecated/removed Kubernetes API versions in manifests, Helm releases, or clusters | Medium; necessary but not semantic proof |
| Stack compatibility | [k8mpatible](https://github.com/skeptic-ai/k8mpatible) | Curated compatibility relationships for a set of installed tools | Medium; useful input but currently a small static matrix |
| Progressive delivery | [Argo Rollouts](https://github.com/argoproj/argo-rollouts) | Canary/blue-green rollout, metric analysis, promotion and rollback | Low for workload rollout; does not solve CRD migration proof |
| Policy and configuration | [Kyverno](https://github.com/kyverno/kyverno), [Polaris](https://github.com/FairwindsOps/polaris), [Kubescape](https://github.com/kubescape/kubescape) | Policy, best-practice, compliance, security, and configuration checks | Low for another scanner |

## Why CRD upgrades are the right first wedge

Kubernetes' own versioning model creates several non-obvious failure modes:

- [Changing the storage version does not automatically convert existing objects](https://kubernetes.io/docs/tasks/extend-kubernetes/custom-resources/custom-resource-definition-versioning/).
- A version cannot safely be removed while it remains in
  `status.storedVersions`.
- `None` conversion changes the API version but does not transform differently
  represented data.
- A schema can be accepted as a CRD update while later writes prune fields or
  reject old objects.
- [Helm deliberately does not upgrade or delete CRDs](https://docs.helm.sh/docs/chart_best_practices/custom_resource_definitions/);
  projects commonly create their own upgrade jobs or procedures.

Existing tools cover pieces of the problem: deprecation discovery, static
version compatibility, server-side dry-run, schema policy, or progressive
workload delivery. The gap is assembling live evidence into one release gate.

It is also an efficient product wedge:

- No model call is needed to calculate a verdict.
- A single list of the target CRs plus two CRD documents is enough for the
  first assessment.
- It is useful locally, in CI, and as a Kubernetes controller.
- False-positive and false-negative rates can be benchmarked with fixtures.
- The proof report naturally becomes an admission decision or supply-chain
  attestation.

## Product shape

### Inputs

- current CRD and `status.storedVersions`
- proposed CRD rendered from Helm/Kustomize/operator bundle
- live CR snapshots
- later: conversion webhook, admission chain, API audit metrics, operator
  version, and target Kubernetes version

### Deterministic evidence plane

- identity and version state machine
- old/new structural schema diff
- live resource validation
- stored-version migration state
- webhook round-trip equality and loss detection
- API-client usage of versions scheduled for removal
- target-specific RBAC and redaction

### Optional reasoning plane

- explain why evidence blocks the change
- draft a migration job or manifest patch
- summarize impacted owners and namespaces
- generate a pull request

The reasoning plane must not turn a failed proof into a pass.

### Output

```text
PASS / REVIEW / BLOCK
  finding code
  exact schema path
  affected object identities
  current and proposed evidence
  required migration
  proof digest
```

## Suggested roadmap

### v0.1 — implemented in this repository

- offline and live CLI
- `ChangeAssessment` controller
- CRD identity/version/storage checks
- common OpenAPI schema compatibility checks
- live resource evidence
- JSON proof report
- target-specific RBAC pattern

### v0.2 — conversion proof

- call conversion webhooks with recorded `ConversionReview` objects
- test old → new → old and new → old → new
- canonicalize defaulted/pruned values before comparison
- detect webhook service, CA, and review-version incompatibility

### v0.3 — release integration

- render Helm and Kustomize inputs
- GitHub/GitLab check output
- Argo CD and Flux integration
- signed report attached to image/chart provenance

### v0.4 — full upgrade rehearsal

- operator/controller compatibility probes
- admission webhook replay
- API audit analysis for remaining old-version clients
- storage migration plan and completion verification
- ephemeral target-version cluster rehearsal

## Success metrics

- unsafe changes caught before production
- percentage of findings backed by an exact object/path
- false-block rate on a public CRD migration corpus
- time and memory for 10,000 / 100,000 live CRs
- zero target mutations during assessment
- successful old/new conversion round trips
- mean time from blocked proof to a verified migration

## Important product boundary

Do not market the first version as an autonomous cluster fixer. Market it as a
release safety instrument. Trust is much easier to earn when the agent begins
read-only, produces reproducible evidence, and is valuable before it is granted
mutation rights.
