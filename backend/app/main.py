"""
FastAPI 应用启动入口。
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import config, jobs, license, models, preview
from app.api.ws import jobs as ws_jobs
from app.core.build_info import APP_VERSION
from app.core.database import init_db, get_db_path
from app.core.license_middleware import LicenseMiddleware
from app.core.logging import get_logger, setup_logging
from app.core.settings import settings
from app.services.queue import job_queue
from app.services.license_service import migrate_legacy_license_store
from app.core.license_policy import enforcement, runtime_build_consistent
from shared.protocol.schemas import API_VERSION, HealthResponse

# 初始化日志
setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理：启动时初始化数据库和队列，关闭时清理资源。"""
    import time as _time
    _t0 = _time.perf_counter()
    logger.info("backend_starting", version=API_VERSION, app_version=APP_VERSION,
                license_dev_skip=settings.license_dev_skip)
    if not runtime_build_consistent():
        raise RuntimeError("release sidecar build-mode consistency check failed")
    await init_db()
    await migrate_legacy_license_store(get_db_path())
    logger.info("startup_init_db_done", elapsed=round(_time.perf_counter() - _t0, 2))
    _t1 = _time.perf_counter()
    from app.services.config_service import get_app_config
    try:
        cfg = await get_app_config()
        worker_count = max(1, min(int(getattr(cfg, "max_concurrency", 1)), 4))
    except Exception:
        worker_count = 1
    logger.info("queue_starting", worker_count=worker_count)
    await job_queue.start(worker_count=worker_count)
    logger.info("startup_queue_done", elapsed=round(_time.perf_counter() - _t1, 2))
    # 不在启动时预检模型（避免加载 SenseVoice 893MB 模型导致 OOM 崩溃反复重启）
    # 模型在首次加工任务时惰性加载，加载失败自动降级
    logger.info("startup_ready", total_elapsed=round(_time.perf_counter() - _t0, 2))
    yield
    await job_queue.stop()
    logger.info("backend_stopping")


# 创建 FastAPI 实例
app = FastAPI(
    title=settings.app_name,
    version=API_VERSION,
    lifespan=lifespan,
)

# 注册中间件
app.add_middleware(LicenseMiddleware)          # 许可证校验（写操作）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(jobs.router)
app.include_router(config.router)
app.include_router(license.router)
app.include_router(models.router)
app.include_router(preview.router)
app.include_router(ws_jobs.router)

# PRD-facing aliases. The imported PyChramProject backend originally exposes
# routes at /jobs and /ws/jobs/{job_id}; the new project standardizes on /api.
app.include_router(jobs.router, prefix="/api")
app.include_router(config.router, prefix="/api")
app.include_router(license.router, prefix="/api")
app.include_router(models.router, prefix="/api")
app.include_router(preview.router, prefix="/api")
app.include_router(ws_jobs.router, prefix="/api")


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """健康检查端点。"""
    return HealthResponse(
        status="ok",
        version=API_VERSION,
        capabilities={
            "output_root_contract": True,
            "date_batch_output_layout": True,
            "date_flat_output_layout": True,
            "artifact_cleanup": True,
            "stage_progress_mapping": True,
            "job_user_name_contract": True,
            "model_download": True,
            "license_enforcement": enforcement() == "required",
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request, exc: Exception):
    """全局异常捕获，防止泄露内部错误。"""
    logger.exception("unhandled_exception", error=str(exc))
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
