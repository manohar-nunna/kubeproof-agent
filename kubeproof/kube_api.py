from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

JSON = Any


class KubernetesAPIError(RuntimeError):
    pass


class KubernetesAPI:
    def __init__(
        self,
        *,
        server: str | None = None,
        token: str | None = None,
        ca_file: str | None = None,
    ) -> None:
        host = os.getenv("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        self.server = (server or f"https://{host}:{port}").rstrip("/")
        token_path = Path(
            "/var/run/secrets/kubernetes.io/serviceaccount/token"
        )
        if token is None and token_path.exists():
            token = token_path.read_text(encoding="utf-8").strip()
        self.token = token
        default_ca = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
        selected_ca = ca_file or (default_ca if Path(default_ca).exists() else None)
        self.context = ssl.create_default_context(cafile=selected_ca)

    def get(self, path: str) -> Mapping[str, JSON]:
        return self._request("GET", path)

    def patch(self, path: str, value: Mapping[str, JSON]) -> Mapping[str, JSON]:
        return self._request(
            "PATCH",
            path,
            value,
            content_type="application/merge-patch+json",
        )

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, JSON] | None = None,
        *,
        content_type: str = "application/json",
    ) -> Mapping[str, JSON]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = json.dumps(body, separators=(",", ":")).encode()
            headers["Content-Type"] = content_type
        request = urllib.request.Request(
            f"{self.server}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(
                request,
                context=self.context,
                timeout=30,
            ) as response:
                value = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise KubernetesAPIError(
                f"{method} {path} returned HTTP {exc.code}: {detail}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise KubernetesAPIError(f"{method} {path} failed: {exc}") from exc
        if not isinstance(value, Mapping):
            raise KubernetesAPIError(f"{method} {path} returned a non-object")
        return value


def api_segment(value: str) -> str:
    return urllib.parse.quote(value, safe="")
