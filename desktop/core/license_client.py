"""Single desktop entry point for the local sidecar license API."""
from __future__ import annotations

from typing import Any

import requests


class LicenseClientError(RuntimeError):
    pass


class LicenseClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        try:
            response = requests.request(method, f"{self.base_url}/api/license{path}", timeout=15, **kwargs)
            if response.status_code >= 400:
                try:
                    detail = response.json().get("detail", {})
                    message = detail.get("message", detail) if isinstance(detail, dict) else detail
                except ValueError:
                    message = "许可证服务暂不可用"
                raise LicenseClientError(str(message))
            return response.json()
        except requests.RequestException as exc:
            raise LicenseClientError("无法连接本地许可证服务") from exc

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/status")

    def import_text(self, license_text: str) -> dict[str, Any]:
        return self._request("POST", "/import", json={"license_text": license_text})

    def remove(self) -> dict[str, Any]:
        return self._request("POST", "/remove", json={"confirmed": True})
