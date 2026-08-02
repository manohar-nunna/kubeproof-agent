from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .model import Finding, Report

JSON = Any
BLOCKER = "blocker"
WARNING = "warning"
INFO = "info"


def assess_crd_change(
    current: Mapping[str, JSON] | None,
    proposed: Mapping[str, JSON],
    resources: Iterable[Mapping[str, JSON]] = (),
) -> Report:
    """Assess CRD compatibility without mutating cluster state."""

    resource_list = list(resources)
    findings: list[Finding] = []

    proposed_name = _metadata_name(proposed)
    current_name = _metadata_name(current) if current else ""
    if not proposed_name:
        findings.append(
            Finding(
                code="INVALID_PROPOSED_CRD",
                severity=BLOCKER,
                message="The proposed object has no metadata.name.",
                path="$.metadata.name",
            )
        )

    if current and current_name != proposed_name:
        findings.append(
            Finding(
                code="CRD_IDENTITY_CHANGED",
                severity=BLOCKER,
                message=(
                    f"The proposal targets {proposed_name!r}, but the installed CRD "
                    f"is {current_name!r}."
                ),
                path="$.metadata.name",
                evidence={"current": current_name, "proposed": proposed_name},
            )
        )

    proposed_spec = _mapping(proposed.get("spec"))
    current_spec = _mapping(current.get("spec")) if current else {}
    _check_identity(current_spec, proposed_spec, findings)

    proposed_versions = _version_map(proposed_spec)
    current_versions = _version_map(current_spec)
    proposed_storage = _storage_versions(proposed_versions)
    current_storage = _storage_versions(current_versions)

    if len(proposed_storage) != 1:
        findings.append(
            Finding(
                code="INVALID_STORAGE_VERSION_COUNT",
                severity=BLOCKER,
                message=(
                    "A CRD must have exactly one storage version; the proposal has "
                    f"{len(proposed_storage)}."
                ),
                path="$.spec.versions",
                evidence={"storageVersions": proposed_storage},
            )
        )

    stored_versions = _string_list(
        _mapping(current.get("status")).get("storedVersions") if current else None
    )
    missing_stored = sorted(set(stored_versions) - set(proposed_versions))
    if missing_stored:
        findings.append(
            Finding(
                code="STORED_VERSION_REMOVED",
                severity=BLOCKER,
                message=(
                    "The proposal removes versions that still appear in "
                    "status.storedVersions. Migrate stored objects before removing them."
                ),
                path="$.status.storedVersions",
                evidence={"removedStoredVersions": missing_stored},
            )
        )

    if current_storage and proposed_storage and current_storage != proposed_storage:
        findings.append(
            Finding(
                code="STORAGE_VERSION_CHANGED",
                severity=WARNING,
                message=(
                    f"Storage changes from {current_storage[0]} to "
                    f"{proposed_storage[0]}. Changing the flag does not rewrite "
                    "objects already stored in etcd; plan and verify a storage migration."
                ),
                path="$.spec.versions",
                evidence={
                    "currentStorageVersion": current_storage[0],
                    "proposedStorageVersion": proposed_storage[0],
                },
            )
        )

    removed_served = sorted(
        name
        for name, version in current_versions.items()
        if version.get("served") is True
        and (
            name not in proposed_versions
            or proposed_versions[name].get("served") is not True
        )
    )
    if removed_served:
        findings.append(
            Finding(
                code="SERVED_VERSION_REMOVED",
                severity=WARNING,
                message=(
                    "One or more served API versions are removed. Existing clients, "
                    "GitOps manifests, and webhooks may still call them."
                ),
                path="$.spec.versions",
                evidence={"removedServedVersions": removed_served},
            )
        )

    _check_conversion_strategy(proposed_spec, proposed_versions, findings)

    resources_by_version: dict[str, list[Mapping[str, JSON]]] = {}
    for resource in resource_list:
        api_version = str(resource.get("apiVersion", ""))
        version = api_version.rsplit("/", 1)[-1]
        resources_by_version.setdefault(version, []).append(resource)

        proposed_version = proposed_versions.get(version)
        resource_id = _resource_id(resource)
        if not proposed_version or proposed_version.get("served") is not True:
            findings.append(
                Finding(
                    code="RESOURCE_VERSION_NOT_SERVED",
                    severity=BLOCKER,
                    message=(
                        f"{resource_id} uses {api_version}, which the proposed CRD "
                        "does not serve."
                    ),
                    path="$.apiVersion",
                    resources=(resource_id,),
                    evidence={"apiVersion": api_version},
                )
            )
            continue

        schema = _version_schema(proposed_version)
        validation_errors = list(_validate(resource, schema, "$"))
        for error_code, path, message, evidence in validation_errors:
            findings.append(
                Finding(
                    code=error_code,
                    severity=BLOCKER,
                    message=f"{resource_id}: {message}",
                    path=path,
                    resources=(resource_id,),
                    evidence=evidence,
                )
            )

    for version_name in sorted(set(current_versions) & set(proposed_versions)):
        _diff_schemas(
            _version_schema(current_versions[version_name]),
            _version_schema(proposed_versions[version_name]),
            path="$",
            resources=resources_by_version.get(version_name, []),
            findings=findings,
            version=version_name,
        )

    findings = _deduplicate_findings(findings)
    blocker_count = sum(finding.severity == BLOCKER for finding in findings)
    warning_count = sum(finding.severity == WARNING for finding in findings)
    risk_score = min(100, blocker_count * 35 + warning_count * 10)
    verdict = "BLOCK" if blocker_count else "REVIEW" if warning_count else "PASS"
    summary = (
        f"{verdict}: evaluated {len(resource_list)} live resource(s); "
        f"found {blocker_count} blocker(s) and {warning_count} warning(s)."
    )
    generation = hashlib.sha256(
        json.dumps(proposed, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:12]

    return Report(
        verdict=verdict,
        risk_score=risk_score,
        summary=summary,
        crd=proposed_name,
        proposed_generation=generation,
        resources_evaluated=len(resource_list),
        findings=tuple(findings),
    )


def _check_identity(
    current_spec: Mapping[str, JSON],
    proposed_spec: Mapping[str, JSON],
    findings: list[Finding],
) -> None:
    for field in ("group", "scope"):
        current_value = current_spec.get(field)
        proposed_value = proposed_spec.get(field)
        if current_value is not None and current_value != proposed_value:
            findings.append(
                Finding(
                    code=f"CRD_{field.upper()}_CHANGED",
                    severity=BLOCKER,
                    message=(
                        f"CRD {field} changes from {current_value!r} to "
                        f"{proposed_value!r}; treat this as a new CRD and migrate explicitly."
                    ),
                    path=f"$.spec.{field}",
                    evidence={"current": current_value, "proposed": proposed_value},
                )
            )

    current_names = _mapping(current_spec.get("names"))
    proposed_names = _mapping(proposed_spec.get("names"))
    for field in ("plural", "kind"):
        current_value = current_names.get(field)
        proposed_value = proposed_names.get(field)
        if current_value is not None and current_value != proposed_value:
            findings.append(
                Finding(
                    code=f"CRD_{field.upper()}_CHANGED",
                    severity=BLOCKER,
                    message=(
                        f"CRD {field} changes from {current_value!r} to "
                        f"{proposed_value!r}; this is an identity change."
                    ),
                    path=f"$.spec.names.{field}",
                    evidence={"current": current_value, "proposed": proposed_value},
                )
            )


def _check_conversion_strategy(
    proposed_spec: Mapping[str, JSON],
    versions: Mapping[str, Mapping[str, JSON]],
    findings: list[Finding],
) -> None:
    served = [
        version
        for version in versions.values()
        if version.get("served") is True
    ]
    if len(served) < 2:
        return

    schemas = {
        json.dumps(_version_schema(version), sort_keys=True, separators=(",", ":"))
        for version in served
    }
    conversion = _mapping(proposed_spec.get("conversion"))
    strategy = conversion.get("strategy", "None")
    if len(schemas) > 1 and strategy == "None":
        findings.append(
            Finding(
                code="DIVERGENT_SCHEMAS_WITHOUT_WEBHOOK",
                severity=WARNING,
                message=(
                    "Multiple served versions have different schemas but conversion "
                    "strategy is None. Verify round-trip conversion and field preservation."
                ),
                path="$.spec.conversion",
                evidence={
                    "servedVersions": [
                        str(version.get("name", "")) for version in served
                    ]
                },
            )
        )
    if strategy == "Webhook":
        webhook = _mapping(conversion.get("webhook"))
        client = _mapping(webhook.get("clientConfig"))
        if not client.get("service") and not client.get("url"):
            findings.append(
                Finding(
                    code="INVALID_CONVERSION_WEBHOOK",
                    severity=BLOCKER,
                    message="Webhook conversion has neither a service nor URL endpoint.",
                    path="$.spec.conversion.webhook.clientConfig",
                )
            )


def _diff_schemas(
    current: Mapping[str, JSON],
    proposed: Mapping[str, JSON],
    *,
    path: str,
    resources: Sequence[Mapping[str, JSON]],
    findings: list[Finding],
    version: str,
) -> None:
    current_type = current.get("type")
    proposed_type = proposed.get("type")
    if current_type and proposed_type and current_type != proposed_type:
        findings.append(
            Finding(
                code="FIELD_TYPE_CHANGED",
                severity=WARNING,
                message=(
                    f"{path} changes type from {current_type!r} to "
                    f"{proposed_type!r} in version {version}."
                ),
                path=path,
                evidence={
                    "version": version,
                    "currentType": current_type,
                    "proposedType": proposed_type,
                },
            )
        )

    current_enum = current.get("enum")
    proposed_enum = proposed.get("enum")
    if isinstance(current_enum, list) and isinstance(proposed_enum, list):
        removed = [value for value in current_enum if value not in proposed_enum]
        if removed:
            findings.append(
                Finding(
                    code="ENUM_NARROWED",
                    severity=WARNING,
                    message=f"{path} removes allowed enum values in version {version}.",
                    path=path,
                    evidence={"version": version, "removedValues": removed},
                )
            )

    for keyword, direction in (
        ("minimum", "higher"),
        ("exclusiveMinimum", "higher"),
        ("minLength", "higher"),
        ("minItems", "higher"),
        ("maximum", "lower"),
        ("exclusiveMaximum", "lower"),
        ("maxLength", "lower"),
        ("maxItems", "lower"),
    ):
        old_value = current.get(keyword)
        new_value = proposed.get(keyword)
        if not _is_number(old_value) or not _is_number(new_value):
            continue
        tightened = new_value > old_value if direction == "higher" else new_value < old_value
        if tightened:
            findings.append(
                Finding(
                    code="CONSTRAINT_TIGHTENED",
                    severity=WARNING,
                    message=(
                        f"{path} tightens {keyword} from {old_value} to "
                        f"{new_value} in version {version}."
                    ),
                    path=path,
                    evidence={
                        "version": version,
                        "constraint": keyword,
                        "current": old_value,
                        "proposed": new_value,
                    },
                )
            )

    for keyword in ("x-kubernetes-list-type", "x-kubernetes-map-type"):
        old_value = current.get(keyword)
        new_value = proposed.get(keyword)
        if old_value is not None and new_value is not None and old_value != new_value:
            findings.append(
                Finding(
                    code="KUBERNETES_TOPOLOGY_CHANGED",
                    severity=WARNING,
                    message=(
                        f"{path} changes {keyword} from {old_value!r} to "
                        f"{new_value!r} in version {version}."
                    ),
                    path=path,
                    evidence={
                        "version": version,
                        "keyword": keyword,
                        "current": old_value,
                        "proposed": new_value,
                    },
                )
            )

    current_required = set(_string_list(current.get("required")))
    proposed_required = set(_string_list(proposed.get("required")))
    current_properties = _mapping(current.get("properties"))
    proposed_properties = _mapping(proposed.get("properties"))

    for name in sorted(proposed_required - current_required):
        child_path = _join_path(path, name)
        child_schema = _mapping(proposed_properties.get(name))
        if "default" not in child_schema:
            affected = tuple(
                _resource_id(resource)
                for resource in resources
                if _get_path(resource, child_path) is _MISSING
            )
            findings.append(
                Finding(
                    code="REQUIRED_FIELD_ADDED",
                    severity=BLOCKER if affected else WARNING,
                    message=(
                        f"{child_path} becomes required without a default in version "
                        f"{version}."
                    ),
                    path=child_path,
                    resources=affected,
                    evidence={"version": version, "missingIn": list(affected)},
                )
            )

    for name in sorted(set(current_properties) - set(proposed_properties)):
        child_path = _join_path(path, name)
        affected = tuple(
            _resource_id(resource)
            for resource in resources
            if _get_path(resource, child_path) is not _MISSING
        )
        findings.append(
            Finding(
                code="FIELD_REMOVED",
                severity=BLOCKER if affected else WARNING,
                message=(
                    f"{child_path} is removed from the schema in version {version}; "
                    "a later write may prune data."
                ),
                path=child_path,
                resources=affected,
                evidence={"version": version, "presentIn": list(affected)},
            )
        )

    for name in sorted(set(current_properties) & set(proposed_properties)):
        _diff_schemas(
            _mapping(current_properties[name]),
            _mapping(proposed_properties[name]),
            path=_join_path(path, name),
            resources=resources,
            findings=findings,
            version=version,
        )

    current_items = _mapping(current.get("items"))
    proposed_items = _mapping(proposed.get("items"))
    if current_items and proposed_items:
        _diff_schemas(
            current_items,
            proposed_items,
            path=f"{path}[*]",
            resources=resources,
            findings=findings,
            version=version,
        )


def _validate(
    value: JSON,
    schema: Mapping[str, JSON],
    path: str,
) -> Iterable[tuple[str, str, str, dict[str, JSON]]]:
    if not schema or schema.get("x-kubernetes-preserve-unknown-fields") is True:
        return

    if value is None:
        if schema.get("nullable") is True:
            return
        yield (
            "SCHEMA_VALIDATION_FAILED",
            path,
            "null is not permitted by the proposed schema",
            {"constraint": "nullable"},
        )
        return

    if schema.get("x-kubernetes-int-or-string") is True:
        if not (_is_integer(value) or isinstance(value, str)):
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                "value is neither an integer nor a string",
                {"constraint": "x-kubernetes-int-or-string", "value": value},
            )
        return

    schema_type = schema.get("type")
    if schema_type and not _matches_type(value, schema_type):
        yield (
            "SCHEMA_VALIDATION_FAILED",
            path,
            f"value has type {_json_type(value)!r}; expected {schema_type!r}",
            {
                "constraint": "type",
                "expected": schema_type,
                "actual": _json_type(value),
            },
        )
        return

    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        yield (
            "SCHEMA_VALIDATION_FAILED",
            path,
            f"value {value!r} is not in the proposed enum",
            {"constraint": "enum", "value": value, "allowed": schema["enum"]},
        )

    if isinstance(value, Mapping):
        required = _string_list(schema.get("required"))
        for name in required:
            if name not in value:
                yield (
                    "SCHEMA_VALIDATION_FAILED",
                    _join_path(path, name),
                    f"required field {name!r} is missing",
                    {"constraint": "required", "field": name},
                )

        properties = _mapping(schema.get("properties"))
        for name, child_value in value.items():
            if name in properties:
                yield from _validate(
                    child_value,
                    _mapping(properties[name]),
                    _join_path(path, str(name)),
                )
            elif (
                name not in {"apiVersion", "kind", "metadata"}
                and schema.get("additionalProperties") is False
            ):
                yield (
                    "SCHEMA_VALIDATION_FAILED",
                    _join_path(path, str(name)),
                    f"field {name!r} is not allowed by the proposed schema",
                    {"constraint": "additionalProperties", "field": name},
                )
            elif isinstance(schema.get("additionalProperties"), Mapping):
                yield from _validate(
                    child_value,
                    _mapping(schema["additionalProperties"]),
                    _join_path(path, str(name)),
                )

    if isinstance(value, list):
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        if _is_number(minimum) and len(value) < minimum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"array has {len(value)} item(s); minimum is {minimum}",
                {"constraint": "minItems", "actual": len(value), "minimum": minimum},
            )
        if _is_number(maximum) and len(value) > maximum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"array has {len(value)} item(s); maximum is {maximum}",
                {"constraint": "maxItems", "actual": len(value), "maximum": maximum},
            )
        item_schema = _mapping(schema.get("items"))
        for index, item in enumerate(value):
            yield from _validate(item, item_schema, f"{path}[{index}]")

    if isinstance(value, str):
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if _is_number(minimum) and len(value) < minimum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"string length {len(value)} is below {minimum}",
                {"constraint": "minLength", "actual": len(value), "minimum": minimum},
            )
        if _is_number(maximum) and len(value) > maximum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"string length {len(value)} exceeds {maximum}",
                {"constraint": "maxLength", "actual": len(value), "maximum": maximum},
            )
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            try:
                matched = re.search(pattern, value) is not None
            except re.error:
                matched = True
            if not matched:
                yield (
                    "SCHEMA_VALIDATION_FAILED",
                    path,
                    f"string does not match proposed pattern {pattern!r}",
                    {"constraint": "pattern", "pattern": pattern},
                )

    if _is_number(value):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        exclusive_minimum = schema.get("exclusiveMinimum")
        exclusive_maximum = schema.get("exclusiveMaximum")
        if _is_number(minimum) and value < minimum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"value {value} is below minimum {minimum}",
                {"constraint": "minimum", "value": value, "minimum": minimum},
            )
        if _is_number(maximum) and value > maximum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"value {value} exceeds maximum {maximum}",
                {"constraint": "maximum", "value": value, "maximum": maximum},
            )
        if _is_number(exclusive_minimum) and value <= exclusive_minimum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"value {value} must be greater than {exclusive_minimum}",
                {
                    "constraint": "exclusiveMinimum",
                    "value": value,
                    "exclusiveMinimum": exclusive_minimum,
                },
            )
        if _is_number(exclusive_maximum) and value >= exclusive_maximum:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"value {value} must be less than {exclusive_maximum}",
                {
                    "constraint": "exclusiveMaximum",
                    "value": value,
                    "exclusiveMaximum": exclusive_maximum,
                },
            )

    for subschema in _mapping_list(schema.get("allOf")):
        yield from _validate(value, subschema, path)

    any_of = _mapping_list(schema.get("anyOf"))
    if any_of and not any(not list(_validate(value, subschema, path)) for subschema in any_of):
        yield (
            "SCHEMA_VALIDATION_FAILED",
            path,
            "value does not satisfy any proposed anyOf branch",
            {"constraint": "anyOf"},
        )

    one_of = _mapping_list(schema.get("oneOf"))
    if one_of:
        matches = sum(not list(_validate(value, subschema, path)) for subschema in one_of)
        if matches != 1:
            yield (
                "SCHEMA_VALIDATION_FAILED",
                path,
                f"value satisfies {matches} oneOf branches; expected exactly one",
                {"constraint": "oneOf", "matches": matches},
            )


def _version_map(spec: Mapping[str, JSON]) -> dict[str, Mapping[str, JSON]]:
    result: dict[str, Mapping[str, JSON]] = {}
    versions = spec.get("versions")
    if not isinstance(versions, list):
        return result
    for version in versions:
        if isinstance(version, Mapping) and version.get("name"):
            result[str(version["name"])] = version
    return result


def _version_schema(version: Mapping[str, JSON]) -> Mapping[str, JSON]:
    return _mapping(_mapping(version.get("schema")).get("openAPIV3Schema"))


def _storage_versions(
    versions: Mapping[str, Mapping[str, JSON]],
) -> list[str]:
    return sorted(
        name for name, version in versions.items() if version.get("storage") is True
    )


def _metadata_name(obj: Mapping[str, JSON] | None) -> str:
    return str(_mapping(obj.get("metadata")).get("name", "")) if obj else ""


def _resource_id(resource: Mapping[str, JSON]) -> str:
    metadata = _mapping(resource.get("metadata"))
    name = str(metadata.get("name", "<unnamed>"))
    namespace = metadata.get("namespace")
    kind = str(resource.get("kind", "Resource"))
    return f"{namespace}/{kind}/{name}" if namespace else f"{kind}/{name}"


def _mapping(value: JSON) -> Mapping[str, JSON]:
    return value if isinstance(value, Mapping) else {}


def _mapping_list(value: JSON) -> list[Mapping[str, JSON]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _string_list(value: JSON) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str)]


def _is_number(value: JSON) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_integer(value: JSON) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _matches_type(value: JSON, expected: JSON) -> bool:
    if isinstance(expected, list):
        return any(_matches_type(value, item) for item in expected)
    return {
        "object": isinstance(value, Mapping),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "integer": _is_integer(value),
        "number": _is_number(value),
        "boolean": isinstance(value, bool),
        "null": value is None,
    }.get(str(expected), True)


def _json_type(value: JSON) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if _is_integer(value):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return type(value).__name__


def _join_path(path: str, name: str) -> str:
    return f"{path}.{name}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name) else f"{path}[{name!r}]"


_MISSING = object()


def _get_path(resource: Mapping[str, JSON], path: str) -> JSON:
    if "[*]" in path:
        return _MISSING
    parts = path.removeprefix("$.").split(".") if path != "$" else []
    value: JSON = resource
    for part in parts:
        if not isinstance(value, Mapping) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _deduplicate_findings(findings: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, str, tuple[str, ...], str]] = set()
    result: list[Finding] = []
    order = {BLOCKER: 0, WARNING: 1, INFO: 2}
    required_coverage = {
        (finding.path, resource)
        for finding in findings
        if finding.code == "REQUIRED_FIELD_ADDED"
        for resource in finding.resources
    }
    for finding in sorted(
        findings,
        key=lambda item: (
            order.get(item.severity, 9),
            item.code,
            item.path,
            item.resources,
        ),
    ):
        if (
            finding.code == "SCHEMA_VALIDATION_FAILED"
            and finding.evidence.get("constraint") == "required"
            and finding.resources
            and all(
                (finding.path, resource) in required_coverage
                for resource in finding.resources
            )
        ):
            continue
        key = (finding.code, finding.path, finding.resources, finding.message)
        if key not in seen:
            seen.add(key)
            result.append(finding)
    return result
