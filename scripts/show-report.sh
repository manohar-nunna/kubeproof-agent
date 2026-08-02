#!/usr/bin/env sh
set -eu

ASSESSMENT=${1:-unsafe-upgrade}
NAMESPACE=${2:-kubeproof-e2e}
FORMAT=${3:-text}
KUBECTL_BIN=${KUBECTL_BIN:-kubectl}

report_json() {
  "$KUBECTL_BIN" -n "$NAMESPACE" get changeassessment "$ASSESSMENT" \
    -o 'jsonpath={.status.report}'
  printf '\n'
}

case "$FORMAT" in
  json)
    if command -v jq >/dev/null 2>&1; then
      report_json | jq .
    elif command -v python3 >/dev/null 2>&1; then
      report_json | python3 -m json.tool
    else
      report_json
    fi
    ;;
  text)
    printf 'KubeProof report: %s\n' "$ASSESSMENT"
    "$KUBECTL_BIN" -n "$NAMESPACE" get changeassessment "$ASSESSMENT" \
      -o 'jsonpath=Verdict: {.status.report.verdict}{"\n"}Risk score: {.status.report.riskScore}{"/100\n"}Resources evaluated: {.status.report.resourcesEvaluated}{"\n"}Summary: {.status.report.summary}{"\n"}{range .status.report.findings[*]}{"\n- "}{.severity}{" "}{.code}{"\n"}{"  Path: "}{.path}{"\n"}{"  Message: "}{.message}{"\n"}{range .resources[*]}{"  Resource: "}{@}{"\n"}{end}{end}'
    ;;
  *)
    echo "usage: $0 [assessment] [namespace] [text|json]" >&2
    exit 2
    ;;
esac
