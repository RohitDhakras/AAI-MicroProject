"""Embedded worker cluster: several gRPC workers inside the API server's own process.

Used where separate worker containers are not possible, e.g. Render's free plan, where services
cannot receive private network traffic from each other. Each worker is still a separate gRPC
server on its own port (127.0.0.1:50051, :50052, ...), and the coordinator talks to them exactly
as it talks to remote workers: heartbeats, least-loaded dispatch, the shared task table and
crash recovery all work the same way.

"Crash" stops only that worker's gRPC server and cancels its running agent tasks (what a real
crash does to them); the coordinator notices the missed heartbeats and re-queues the work.
The worker comes back after ``restart_seconds`` and rejoins the pool.

Enable with EMBEDDED_WORKERS=3 (and optionally EMBEDDED_WORKER_CAPACITY / _RESTART_SECONDS).
"""

from __future__ import annotations

import asyncio

import grpc

from app.cluster.worker_server import WorkerService, build_server
from app.core.logging import get_logger

logger = get_logger(__name__)


class EmbeddedWorker:
    def __init__(self, name: str, port: int, capacity: int, restart_seconds: int) -> None:
        self.name = name
        self.address = f"127.0.0.1:{port}"
        self.capacity = capacity
        self.restart_seconds = restart_seconds
        self.service: WorkerService | None = None
        self.server: grpc.aio.Server | None = None
        self._restart_task: asyncio.Task | None = None

    async def start(self) -> None:
        self.service = WorkerService(self.name, self.capacity, on_crash=self.crash)
        self.server = build_server(self.service, self.address)
        await self.server.start()
        logger.info("embedded_worker_started", worker=self.name, address=self.address)

    async def crash(self) -> None:
        """Behave like a crashed process: stop answering and drop the runs in progress."""
        logger.warning("embedded_worker_crashed", worker=self.name)
        if self.server is not None:
            await self.server.stop(grace=0)
        if self.service is not None:
            for task in list(self.service._tasks):
                task.cancel()
            self.service.active.clear()
        self.server = None
        self._restart_task = asyncio.create_task(self._restart_later())

    async def _restart_later(self) -> None:
        await asyncio.sleep(self.restart_seconds)
        await self.start()
        logger.info("embedded_worker_restarted", worker=self.name)

    async def stop(self) -> None:
        if self._restart_task is not None:
            self._restart_task.cancel()
        if self.server is not None:
            await self.server.stop(grace=1)


class EmbeddedCluster:
    def __init__(self, count: int, base_port: int = 50051, capacity: int = 1, restart_seconds: int = 30) -> None:
        self.workers = [
            EmbeddedWorker(f"worker{index + 1}", base_port + index, capacity, restart_seconds)
            for index in range(count)
        ]

    @property
    def addresses(self) -> list[str]:
        return [worker.address for worker in self.workers]

    async def start(self) -> None:
        for worker in self.workers:
            await worker.start()

    async def stop(self) -> None:
        for worker in self.workers:
            await worker.stop()
