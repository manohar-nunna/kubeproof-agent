#!/usr/bin/env sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
KUBECTL_BIN=${KUBECTL_BIN:-kubectl}
TIMEOUT_SECONDS=${TIMEOUT_SECONDS:-90}
REPORT_FILE=${REPORT_FILE:-$PROJECT_DIR/kubeproof-report.json}

apply() {
  "$KUBECTL_BIN" apply -f "$1"
}

verdict() {
  "$KUBECTL_BIN" -n kubeproof-e2e get changeassessment "$1" \
    -o 'jsonpath={.status.verdict}' 2>/dev/null || true
}

wait_for_verdict() {
  assessment=$1
  expected=$2
  elapsed=0
  while [ "$elapsed" -lt "$TIMEOUT_SECONDS" ]; do
    actual=$(verdict "$assessment")
    if [ -n "$actual" ]; then
      if [ "$actual" != "$expected" ]; then
        echo "$assessment: expected $expected, got $actual" >&2
        "$KUBECTL_BIN" -n kubeproof-e2e get changeassessment "$assessment" -o yaml >&2
        return 1
      fi
      echo "$assessment: $actual"
      return 0
    fi
    sleep 2
    elapsed=$((elapsed + 2))
  done
  echo "$assessment: no verdict after ${TIMEOUT_SECONDS}s" >&2
  "$KUBECTL_BIN" -n kubeproof-system logs deployment/kubeproof-agent --tail=100 >&2 || true
  return 1
}

apply "$PROJECT_DIR/deploy/install.yaml"

if [ -n "${KUBEPROOF_IMAGE:-}" ]; then
  "$KUBECTL_BIN" -n kubeproof-system set image \
    deployment/kubeproof-agent "agent=$KUBEPROOF_IMAGE"
fi

"$KUBECTL_BIN" -n kubeproof-system rollout status \
  deployment/kubeproof-agent --timeout="${TIMEOUT_SECONDS}s"

apply "$PROJECT_DIR/test/e2e/target-crd.yaml"
"$KUBECTL_BIN" wait --for=condition=Established \
  customresourcedefinition/widgets.example.com --timeout="${TIMEOUT_SECONDS}s"
apply "$PROJECT_DIR/test/e2e/target-resources.yaml"
apply "$PROJECT_DIR/test/e2e/target-rbac.yaml"
apply "$PROJECT_DIR/test/e2e/assessments.yaml"

wait_for_verdict safe-upgrade PASS
wait_for_verdict unsafe-upgrade BLOCK

resources_evaluated=$(
  "$KUBECTL_BIN" -n kubeproof-e2e get changeassessment unsafe-upgrade \
    -o 'jsonpath={.status.report.resourcesEvaluated}'
)
if [ "$resources_evaluated" != "2" ]; then
  echo "unsafe-upgrade: expected 2 evaluated resources, got $resources_evaluated" >&2
  exit 1
fi

finding_codes=$(
  "$KUBECTL_BIN" -n kubeproof-e2e get changeassessment unsafe-upgrade \
    -o 'jsonpath={range .status.report.findings[*]}{.code}{"\n"}{end}'
)
echo "$finding_codes" | grep -qx FIELD_REMOVED
echo "$finding_codes" | grep -qx REQUIRED_FIELD_ADDED

echo
KUBECTL_BIN="$KUBECTL_BIN" \
  "$SCRIPT_DIR/show-report.sh" safe-upgrade kubeproof-e2e
echo
KUBECTL_BIN="$KUBECTL_BIN" \
  "$SCRIPT_DIR/show-report.sh" unsafe-upgrade kubeproof-e2e

KUBECTL_BIN="$KUBECTL_BIN" \
  "$SCRIPT_DIR/show-report.sh" unsafe-upgrade kubeproof-e2e json \
  > "$REPORT_FILE"

echo
echo "JSON report: $REPORT_FILE"
echo "KubeProof end-to-end test passed."
