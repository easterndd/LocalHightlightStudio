"""
异步内存任务队列（带工作池）。
"""
from __future__ import annotations

import asyncio

from app.core.logging import get_logger
from app.services.config_service import get_app_config

logger = get_logger(__name__)


class JobQueue:
    """单例任务队列，支持多 worker 并发。"""

    def __init__(self) -> None:
        self._queue = asyncio.Queue()
        self._workers = []
        self._running_jobs = set()
        self._desired_count = 0      # 期望 worker 数（resize 用）
        self._next_worker_id = 0     # worker id 递增

    async def start(self, worker_count: int = 1) -> None:
        """启动 worker 协程。"""
        if self._workers:
            return
        self._desired_count = worker_count
        for _ in range(worker_count):
            self._spawn_worker()

    def _spawn_worker(self) -> None:
        """启动一个 worker。"""
        wid = self._next_worker_id
        self._next_worker_id += 1
        self._workers.append(asyncio.create_task(self._worker_loop(wid)))

    def resize(self, new_count: int) -> None:
        """动态调整 worker 数（运行时改并发无需重启）。

        new_count > 当前：补充 worker。
        new_count < 当前：多余 worker 在当前任务跑完后自行退出（靠 _desired_count 判断）。
        """
        new_count = max(1, min(int(new_count), 8))
        self._desired_count = new_count
        # 补充不足的 worker
        while len([w for w in self._workers if not w.done()]) < new_count:
            self._spawn_worker()
        # 缩容：多余的 worker 会在循环开头检测到超员后退出；为避免它们阻塞在 queue.get，
        # 给每个多余 worker 放一个 __stop__ 信号。
        excess = len([w for w in self._workers if not w.done()]) - new_count
        for _ in range(max(0, excess)):
            try:
                self._queue.put_nowait("__stop__")
            except Exception:
                pass
        logger.info("queue_resized", desired=new_count,
                    alive=len([w for w in self._workers if not w.done()]))

    async def stop(self) -> None:
        """停止所有 worker。"""
        self._desired_count = 0
        for _ in self._workers:
            await self._queue.put("__stop__")
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def enqueue(self, job_id: str) -> None:
        """将任务 ID 放入队列。"""
        if job_id in self._running_jobs:
            return
        await self._queue.put(job_id)

    async def _worker_loop(self, worker_id: int) -> None:
        """Worker 主循环。"""
        logger.info("queue_worker_started", worker_id=worker_id)

        while True:
            # 缩容检查：超过期望 worker 数则自行退出
            alive = [w for w in self._workers if not w.done()]
            if len(alive) > self._desired_count:
                logger.info("queue_worker_shrinking", worker_id=worker_id,
                            alive=len(alive), desired=self._desired_count)
                break
            job_id = await self._queue.get()
            try:
                if job_id == "__stop__":
                    self._queue.task_done()
                    break

                self._running_jobs.add(job_id)
                logger.info("job_dequeued", job_id=job_id, worker_id=worker_id)

                try:
                    config = await get_app_config()
                    if config.pipeline_mode == "mock":
                        from app.services.mock_pipeline import run_mock_job

                        await run_mock_job(job_id)
                    else:
                        from app.services.pipeline_service import run_ai_job

                        await run_ai_job(job_id)
                except Exception as exc:
                    from app.services.mock_pipeline import emit_job_error

                    logger.exception("job_worker_failed", job_id=job_id)
                    await emit_job_error(job_id, "Job worker failed", str(exc))
                finally:
                    self._running_jobs.discard(job_id)
                    self._queue.task_done()

            except Exception as exc:
                logger.exception("worker_loop_crash", worker_id=worker_id, error=str(exc))
                self._queue.task_done()
        # 清理已退出的 worker 引用
        self._workers = [w for w in self._workers if not w.done()]


job_queue = JobQueue()
