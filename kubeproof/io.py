from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

JSON = Any


class InputError(RuntimeError):
    pass


def load_object(path: str) -> Mapping[str, JSON]:
    """Load JSON directly, or ask kubectl to decode a Kubernetes YAML file."""

    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc

    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = _decode_yaml(raw, path)

    if not isinstance(value, Mapping):
        raise InputError(f"{path} must contain one Kubernetes object")
    if value.get("kind") == "List":
        items = value.get("items")
        if isinstance(items, list) and len(items) == 1 and isinstance(items[0], Mapping):
            return items[0]
        raise InputError(f"{path} must contain exactly one Kubernetes object")
    return value


def load_resources(path: str) -> list[Mapping[str, JSON]]:
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc

    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = _decode_yaml(raw, path)

    if isinstance(value, Mapping) and isinstance(value.get("items"), list):
        value = value["items"]
    elif isinstance(value, Mapping):
        value = [value]

    if not isinstance(value, list) or not all(
        isinstance(item, Mapping) for item in value
    ):
        raise InputError(f"{path} must contain a resource, List, or JSON array")
    return list(value)


def run_kubectl_json(arguments: list[str]) -> Mapping[str, JSON]:
    command = ["kubectl", *arguments, "-o", "json"]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise InputError("kubectl is required but was not found on PATH") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise InputError(f"{' '.join(command)} failed: {detail}")
    try:
        value = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise InputError("kubectl returned invalid JSON") from exc
    if not isinstance(value, Mapping):
        raise InputError("kubectl did not return a Kubernetes object")
    return value


def collect_live(
    crd_name: str,
    *,
    context: str | None = None,
) -> tuple[Mapping[str, JSON], list[Mapping[str, JSON]]]:
    context_args = ["--context", context] if context else []
    current = run_kubectl_json([*context_args, "get", "crd", crd_name])
    spec = current.get("spec")
    if not isinstance(spec, Mapping):
        raise InputError(f"installed CRD {crd_name} has no spec")
    names = spec.get("names")
    if not isinstance(names, Mapping):
        raise InputError(f"installed CRD {crd_name} has no spec.names")
    plural = names.get("plural")
    group = spec.get("group")
    if not plural or not group:
        raise InputError(f"installed CRD {crd_name} has no plural/group identity")

    arguments = [*context_args, "get", f"{plural}.{group}"]
    if spec.get("scope") == "Namespaced":
        arguments.append("--all-namespaces")
    resource_list = run_kubectl_json(arguments)
    items = resource_list.get("items")
    if not isinstance(items, list):
        raise InputError("kubectl resource response has no items array")
    return current, [item for item in items if isinstance(item, Mapping)]


def _decode_yaml(raw: str, path: str) -> JSON:
    try:
        import yaml
    except ImportError as exc:
        raise InputError(
            "YAML input requires PyYAML; install the project with "
            "`python -m pip install .` or provide JSON"
        ) from exc
    try:
        documents = [item for item in yaml.safe_load_all(raw) if item is not None]
    except yaml.YAMLError as exc:
        raise InputError(f"cannot parse YAML in {path}: {exc}") from exc
    if len(documents) != 1:
        raise InputError(
            f"{path} contains {len(documents)} YAML documents; expected exactly one"
        )
    return documents[0]
