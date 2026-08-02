from __future__ import annotations

import argparse
import signal
import sys
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .evaluator import assess_crd_change
from .kube_api import KubernetesAPI, KubernetesAPIError, api_segment

JSON = Any
ASSESSMENTS = "/apis/safety.kubeproof.io/v1alpha1/changeassessments"


class Agent:
    def __init__(self, api: KubernetesAPI) -> None:
        self.api = api

    def reconcile_all(self) -> int:
        response = self.api.get(ASSESSMENTS)
        items = response.get("items")
        if not isinstance(items, list):
            raise KubernetesAPIError("ChangeAssessment list has no items array")
        reconciled = 0
        for assessment in items:
            if not isinstance(assessment, Mapping):
                continue
            metadata = _mapping(assessment.get("metadata"))
            status = _mapping(assessment.get("status"))
            generation = metadata.get("generation", 0)
            if status.get("observedGeneration") == generation:
                continue
            self.reconcile(assessment)
            reconciled += 1
        return reconciled

    def reconcile(self, assessment: Mapping[str, JSON]) -> None:
        metadata = _mapping(assessment.get("metadata"))
        spec = _mapping(assessment.get("spec"))
        name = str(metadata.get("name", ""))
        namespace = str(metadata.get("namespace", "default"))
        generation = metadata.get("generation", 0)
        status_path = (
            f"/apis/safety.kubeproof.io/v1alpha1/namespaces/"
            f"{api_segment(namespace)}/changeassessments/{api_segment(name)}/status"
        )

        try:
            proposed = spec.get("proposedCRD")
            if not isinstance(proposed, Mapping):
                raise ValueError("spec.proposedCRD must contain a CRD object")
            crd_name = str(_mapping(proposed.get("metadata")).get("name", ""))
            if not crd_name:
                raise ValueError("spec.proposedCRD.metadata.name is required")

            current = self.api.get(
                "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/"
                f"{api_segment(crd_name)}"
            )
            samples = _samples(spec.get("samples"))
            if samples is None:
                samples = self._collect_live_resources(
                    current,
                    limit=_positive_int(spec.get("liveSampleLimit"), 10_000),
                )
            report = assess_crd_change(current, proposed, samples)
            status = {
                "observedGeneration": generation,
                "phase": "Complete",
                "verdict": report.verdict,
                "riskScore": report.risk_score,
                "report": report.to_dict(),
                "conditions": [
                    {
                        "type": "Assessed",
                        "status": "True",
                        "reason": f"Verdict{report.verdict.title()}",
                        "message": report.summary,
                    }
                ],
            }
        except Exception as exc:
            status = {
                "observedGeneration": generation,
                "phase": "Failed",
                "conditions": [
                    {
                        "type": "Assessed",
                        "status": "False",
                        "reason": type(exc).__name__,
                        "message": str(exc)[:1024],
                    }
                ],
            }
        self.api.patch(status_path, {"status": status})

    def _collect_live_resources(
        self,
        current: Mapping[str, JSON],
        *,
        limit: int,
    ) -> list[Mapping[str, JSON]]:
        spec = _mapping(current.get("spec"))
        names = _mapping(spec.get("names"))
        group = str(spec.get("group", ""))
        plural = str(names.get("plural", ""))
        versions = spec.get("versions")
        if not isinstance(versions, list):
            raise ValueError("installed CRD has no spec.versions")
        served = [
            item
            for item in versions
            if isinstance(item, Mapping) and item.get("served") is True
        ]
        if not served:
            raise ValueError("installed CRD has no served version")
        version = str(served[0].get("name", ""))
        if not group or not plural or not version:
            raise ValueError("installed CRD identity is incomplete")

        path = (
            f"/apis/{api_segment(group)}/{api_segment(version)}/"
            f"{api_segment(plural)}?limit={limit}"
        )
        response = self.api.get(path)
        items = response.get("items")
        if not isinstance(items, list):
            raise KubernetesAPIError("custom resource list has no items array")
        if _mapping(response.get("metadata")).get("continue"):
            raise KubernetesAPIError(
                "resource sample exceeded liveSampleLimit; raise the limit or "
                "provide spec.samples explicitly"
            )
        return [item for item in items if isinstance(item, Mapping)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kubeproof-agent",
        description="Reconcile KubeProof ChangeAssessment resources.",
    )
    parser.add_argument("--once", action="store_true", help="run one reconciliation pass")
    parser.add_argument(
        "--interval",
        type=float,
        default=15.0,
        help="poll interval in seconds (default: 15)",
    )
    parser.add_argument("--api-server", help="override the in-cluster API server URL")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.interval <= 0:
        print("kubeproof-agent: --interval must be positive", file=sys.stderr)
        return 2

    agent = Agent(KubernetesAPI(server=args.api_server))
    if args.once:
        try:
            agent.reconcile_all()
            return 0
        except KubernetesAPIError as exc:
            print(f"kubeproof-agent: {exc}", file=sys.stderr)
            return 1

    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        try:
            agent.reconcile_all()
        except KubernetesAPIError as exc:
            print(f"kubeproof-agent: {exc}", file=sys.stderr)
        deadline = time.monotonic() + args.interval
        while not stopping and time.monotonic() < deadline:
            time.sleep(min(0.5, deadline - time.monotonic()))
    return 0


def _mapping(value: JSON) -> Mapping[str, JSON]:
    return value if isinstance(value, Mapping) else {}


def _samples(value: JSON) -> list[Mapping[str, JSON]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(
        isinstance(item, Mapping) for item in value
    ):
        raise ValueError("spec.samples must be an array of Kubernetes objects")
    return list(value)


def _positive_int(value: JSON, default: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return default


if __name__ == "__main__":
    raise SystemExit(main())
