"""
许可证校验 HTTP 中间件。
对写操作（POST/PUT/DELETE）进行拦截，要求请求头携带有效 token。
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.services.license_service import is_license_valid


class LicenseMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """每个请求进入前检查是否需要许可证。"""
        if self._requires_license(request):
            token = request.headers.get("X-License-Token")
            if not await is_license_valid(token):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": {
                            "code": "LICENSE_INVALID",
                            "message": "License not activated or token missing. Set LICENSE_DEV_SKIP=1 for development.",
                        }
                    },
                )
        return await call_next(request)

    @staticmethod
    def _requires_license(request: Request) -> bool:
        """判断当前请求是否需要许可证（仅对写操作且非白名单路径）。"""
        method = request.method
        # 只对写操作进行拦截
        if method not in {"POST", "PUT", "DELETE", "PATCH"}:
            return False

        path = request.url.path
        # 白名单路径：许可证相关、预览、模型健康检查、文档、健康检查
        if path.startswith("/license") or path.startswith("/preview") or path.startswith("/models") or path in {"/openapi.json", "/redoc", "/docs", "/health", "/config"}:
            return False

        # 具体需要许可证的端点（参考原逻辑）
        # 创建任务、取消任务、更新配置
        if path == "/jobs" and method == "POST":
            return True
        if path.endswith("/cancel") and method == "POST":
            return True
        if path == "/config" and method == "PUT":
            return True

        return False