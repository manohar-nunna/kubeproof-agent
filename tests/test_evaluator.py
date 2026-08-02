from __future__ import annotations

import copy
import unittest

from kubeproof.evaluator import assess_crd_change


def schema(spec_properties: dict | None = None, required: list[str] | None = None) -> dict:
    spec: dict = {
        "type": "object",
        "properties": spec_properties or {},
    }
    if required:
        spec["required"] = required
    return {
        "type": "object",
        "properties": {
            "spec": spec,
        },
    }


def crd(
    versions: list[dict],
    *,
    stored_versions: list[str] | None = None,
) -> dict:
    value = {
        "apiVersion": "apiextensions.k8s.io/v1",
        "kind": "CustomResourceDefinition",
        "metadata": {"name": "widgets.example.com"},
        "spec": {
            "group": "example.com",
            "scope": "Namespaced",
            "names": {
                "plural": "widgets",
                "singular": "widget",
                "kind": "Widget",
            },
            "versions": versions,
        },
    }
    if stored_versions is not None:
        value["status"] = {"storedVersions": stored_versions}
    return value


def version(
    name: str,
    openapi_schema: dict,
    *,
    served: bool = True,
    storage: bool = True,
) -> dict:
    return {
        "name": name,
        "served": served,
        "storage": storage,
        "schema": {"openAPIV3Schema": openapi_schema},
    }


def widget(spec: dict, *, version_name: str = "v1", name: str = "one") -> dict:
    return {
        "apiVersion": f"example.com/{version_name}",
        "kind": "Widget",
        "metadata": {"name": name, "namespace": "default"},
        "spec": spec,
    }


class EvaluatorTests(unittest.TestCase):
    def test_safe_optional_field_is_pass(self) -> None:
        current_schema = schema({"size": {"type": "integer"}})
        proposed_schema = schema(
            {
                "size": {"type": "integer"},
                "color": {"type": "string"},
            }
        )
        report = assess_crd_change(
            crd([version("v1", current_schema)], stored_versions=["v1"]),
            crd([version("v1", proposed_schema)]),
            [widget({"size": 2})],
        )
        self.assertEqual("PASS", report.verdict)
        self.assertEqual(0, report.risk_score)

    def test_required_field_missing_blocks(self) -> None:
        current_schema = schema({"size": {"type": "integer"}})
        proposed_schema = schema(
            {"size": {"type": "integer"}},
            required=["size"],
        )
        report = assess_crd_change(
            crd([version("v1", current_schema)], stored_versions=["v1"]),
            crd([version("v1", proposed_schema)]),
            [widget({})],
        )
        self.assertEqual("BLOCK", report.verdict)
        self.assertIn(
            "REQUIRED_FIELD_ADDED",
            {finding.code for finding in report.findings},
        )

    def test_removing_a_populated_field_blocks(self) -> None:
        current_schema = schema(
            {
                "size": {"type": "integer"},
                "legacy": {"type": "string"},
            }
        )
        proposed_schema = schema({"size": {"type": "integer"}})
        report = assess_crd_change(
            crd([version("v1", current_schema)], stored_versions=["v1"]),
            crd([version("v1", proposed_schema)]),
            [widget({"size": 2, "legacy": "keep-me"})],
        )
        finding = next(
            finding for finding in report.findings if finding.code == "FIELD_REMOVED"
        )
        self.assertEqual("BLOCK", report.verdict)
        self.assertEqual(("default/Widget/one",), finding.resources)

    def test_narrowed_enum_rejecting_live_resource_blocks(self) -> None:
        current_schema = schema(
            {"mode": {"type": "string", "enum": ["fast", "safe"]}}
        )
        proposed_schema = schema(
            {"mode": {"type": "string", "enum": ["safe"]}}
        )
        report = assess_crd_change(
            crd([version("v1", current_schema)], stored_versions=["v1"]),
            crd([version("v1", proposed_schema)]),
            [widget({"mode": "fast"})],
        )
        self.assertEqual("BLOCK", report.verdict)
        self.assertIn(
            "SCHEMA_VALIDATION_FAILED",
            {finding.code for finding in report.findings},
        )

    def test_stored_version_cannot_be_removed(self) -> None:
        base_schema = schema({"size": {"type": "integer"}})
        report = assess_crd_change(
            crd([version("v1", base_schema)], stored_versions=["v1"]),
            crd([version("v2", base_schema)]),
        )
        self.assertEqual("BLOCK", report.verdict)
        finding = next(
            finding
            for finding in report.findings
            if finding.code == "STORED_VERSION_REMOVED"
        )
        self.assertEqual(["v1"], finding.evidence["removedStoredVersions"])

    def test_storage_change_requires_review(self) -> None:
        base_schema = schema({"size": {"type": "integer"}})
        current = crd(
            [version("v1", base_schema)],
            stored_versions=["v1"],
        )
        proposed = crd(
            [
                version("v1", copy.deepcopy(base_schema), storage=False),
                version("v2", copy.deepcopy(base_schema), storage=True),
            ]
        )
        report = assess_crd_change(current, proposed, [widget({"size": 2})])
        self.assertEqual("REVIEW", report.verdict)
        self.assertIn(
            "STORAGE_VERSION_CHANGED",
            {finding.code for finding in report.findings},
        )

    def test_group_identity_change_blocks(self) -> None:
        base_schema = schema()
        current = crd([version("v1", base_schema)], stored_versions=["v1"])
        proposed = crd([version("v1", base_schema)])
        proposed["spec"]["group"] = "other.example.com"
        report = assess_crd_change(current, proposed)
        self.assertEqual("BLOCK", report.verdict)
        self.assertIn(
            "CRD_GROUP_CHANGED",
            {finding.code for finding in report.findings},
        )


if __name__ == "__main__":
    unittest.main()
