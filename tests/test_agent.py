from __future__ import annotations

import unittest

from kubeproof.agent import Agent, ASSESSMENTS

from test_evaluator import crd, schema, version, widget


class FakeAPI:
    def __init__(self, assessment: dict, current: dict) -> None:
        self.assessment = assessment
        self.current = current
        self.patches: list[tuple[str, dict]] = []

    def get(self, path: str) -> dict:
        if path == ASSESSMENTS:
            return {"items": [self.assessment]}
        if path.startswith(
            "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/"
        ):
            return self.current
        raise AssertionError(f"unexpected GET {path}")

    def patch(self, path: str, value: dict) -> dict:
        self.patches.append((path, value))
        return value


class AgentTests(unittest.TestCase):
    def test_reconciles_inline_samples_without_broad_target_rbac(self) -> None:
        base_schema = schema({"size": {"type": "integer"}})
        current = crd([version("v1", base_schema)], stored_versions=["v1"])
        assessment = {
            "apiVersion": "safety.kubeproof.io/v1alpha1",
            "kind": "ChangeAssessment",
            "metadata": {
                "name": "widgets",
                "namespace": "default",
                "generation": 3,
            },
            "spec": {
                "proposedCRD": crd([version("v1", base_schema)]),
                "samples": [widget({"size": 3})],
            },
        }
        api = FakeAPI(assessment, current)
        reconciled = Agent(api).reconcile_all()
        self.assertEqual(1, reconciled)
        self.assertEqual(1, len(api.patches))
        status = api.patches[0][1]["status"]
        self.assertEqual("Complete", status["phase"])
        self.assertEqual("PASS", status["verdict"])
        self.assertEqual(3, status["observedGeneration"])


if __name__ == "__main__":
    unittest.main()
