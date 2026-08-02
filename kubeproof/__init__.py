"""KubeProof: deterministic proof-before-change checks for Kubernetes."""

from .evaluator import assess_crd_change
from .model import Finding, Report

__all__ = ["Finding", "Report", "assess_crd_change"]
__version__ = "0.1.0"
