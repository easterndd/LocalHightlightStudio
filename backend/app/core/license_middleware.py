"""Deny all business side effects until a local license is valid."""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.services.license_service import require_active_license


class LicenseMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if self._requires_license(request) and not await require_active_license():
            return JSONResponse(
                status_code=403,
                content={"detail": {"code": "LICENSE_REQUIRED", "message": "软件尚未激活"}},
            )
        return await call_next(request)

    @staticmethod
    def _requires_license(request: Request) -> bool:
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return False
        path = request.url.path.rstrip("/")
        return not (path == "/license" or path.startswith("/license/") or path == "/api/license" or path.startswith("/api/license/"))
