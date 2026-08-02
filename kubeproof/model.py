from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    path: str = ""
    resources: tuple[str, ...] = ()
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["resources"] = list(self.resources)
        return result


@dataclass(frozen=True)
class Report:
    verdict: str
    risk_score: int
    summary: str
    crd: str
    proposed_generation: str
    resources_evaluated: int
    findings: tuple[Finding, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "apiVersion": "safety.kubeproof.io/v1alpha1",
            "kind": "ProofReport",
            "metadata": {
                "crd": self.crd,
                "proposedGeneration": self.proposed_generation,
            },
            "verdict": self.verdict,
            "riskScore": self.risk_score,
            "summary": self.summary,
            "resourcesEvaluated": self.resources_evaluated,
            "findings": [finding.to_dict() for finding in self.findings],
        }
