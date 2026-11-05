"""The coordinator (master): queues agent runs, assigns them to workers, watches the workers.

* Scheduling strategies:   round_robin | random | least_loaded
* Mutual exclusion:        a queued task is claimed with a compare-and-set UPDATE, so a run
                           can be assigned to exactly one worker at a time.
* Failure detection:       workers are pinged (GetLoad) every PING_SECONDS; after two missed
                           pings a worker is declared dead and its unfinished runs go back to
                           the queue, to resume on another worker from their saved plan.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import grpc
from sqlalchemy import select, update

from app.cluster.rpc import SERVICE, decode, encode
from app.core import database
from app.core.logging import get_logger
from app.models.cluster import ClusterTask
from app.services.agent.trail_logger import TrailLogger

logger = get_logger(__name__)

STRATEGIES = ("round_robin", "random", "least_loaded")
PING_SECONDS = 2.0
MISSES_TO_DECLARE_DEAD = 2


class WorkerHandle:
    def __init__(self, address: str) -> None:
        self.address = address
        self.name = address.split(":")[0]
        self.channel = grpc.aio.insecure_channel(address)
        self.alive = False
        self.misses = 0
        self.active = 0
        self.capacity = 2
        self.completed = 0
        self.cpu = 0.0
        self.enabled = True  # in the scheduling pool (False = standby: alive but gets no new tasks)
        self.host = ""
        self.pid = 0
        self.inflight = 0  # assigned by us but not yet reflected in `active`
        self.last_seen: float | None = None

    def _call(self, method: str):
        return self.channel.unary_unary(f"/{SERVICE}/{method}", request_serializer=lambda b: b,
                                        response_deserializer=lambda b: b)

    async def rpc(self, method: str, payload: dict[str, Any] | None = None, timeout: float = 3.0) -> dict[str, Any]:
        return decode(await self._call(method)(encode(payload or {}), timeout=timeout))

    @property
    def load(self) -> int:
        return max(self.active, 0) + self.inflight

    def snapshot(self) -> dict[str, Any]:
        return {"name": self.name, "address": self.address, "alive": self.alive, "active": self.active,
                "capacity": self.capacity, "completed": self.completed, "cpu": self.cpu, "enabled": self.enabled, "host": self.host, "pid": self.pid,
                "last_seen_seconds": None if self.last_seen is None else round(time.time() - self.last_seen, 1)}


class Coordinator:
    def __init__(self, addresses: list[str], active: int | None = None) -> None:
        self.workers = [WorkerHandle(a) for a in addresses]
        for i, w in enumerate(self.workers):  # the rest start on standby and can be added later
            w.enabled = active is None or i < active
        self.strategy = "least_loaded"
        self._rr = 0
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ strategies
    def pick(self, strategy: str) -> WorkerHandle | None:
        free = [w for w in self.workers if w.alive and w.enabled and w.load < w.capacity]
        if not free:
            return None
        if strategy == "random":
            return random.choice(free)
        if strategy == "round_robin":
            n = len(self.workers)
            for i in range(n):
                w = self.workers[(self._rr + i) % n]
                if w in free:
                    self._rr = (self._rr + i + 1) % n
                    return w
            return None
        # least_loaded (dynamic): fewest running tasks relative to capacity, then lowest measured CPU
        return min(free, key=lambda w: (w.load / max(w.capacity, 1), w.cpu, w.completed))

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._tasks:
            return
        self._tasks = [asyncio.create_task(self._monitor_loop()), asyncio.create_task(self._dispatch_loop())]
        logger.info("coordinator_started", workers=[w.address for w in self.workers])

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        self._tasks = []

    # ------------------------------------------------------------------ failure detection
    async def _monitor_loop(self) -> None:
        while True:
            await self.ping_all()
            await asyncio.sleep(PING_SECONDS)

    async def ping_all(self) -> None:
        async def one(w: WorkerHandle) -> None:
            try:
                info = await w.rpc("GetLoad", timeout=1.5)
                was_dead = not w.alive
                w.name = info.get("worker", w.name)
                w.alive, w.misses = True, 0
                w.active, w.capacity, w.completed = info["active"], info["capacity"], info["completed"]
                w.cpu = float(info.get("cpu", 0))
                w.host, w.pid = info.get("host", ""), int(info.get("pid", 0))
                w.inflight = 0
                w.last_seen = time.time()
                if was_dead:
                    logger.info("worker_up", worker=w.name)
            except Exception:  # noqa: BLE001
                w.misses += 1
                if w.alive and w.misses >= MISSES_TO_DECLARE_DEAD:
                    w.alive = False
                    logger.warning("worker_declared_dead", worker=w.name)
                    await self._recover(w)

        await asyncio.gather(*(one(w) for w in self.workers))

    async def _recover(self, dead: WorkerHandle) -> None:
        """Return the dead worker's unfinished runs to the queue so another worker resumes them."""
        async with database.AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(ClusterTask).where(ClusterTask.worker_id == dead.name,
                                          ClusterTask.status.in_(("assigned", "running")))
            )).scalars().all()
            for t in rows:
                t.status, t.note = "queued", f"reassigned: {dead.name} failed"
                t.attempts += 1
                await TrailLogger.log(
                    db=db, run_id=t.run_id, event_type="WORKER_FAILED", agent_name="Coordinator",
                    source="cluster.coordinator", summary=f"Worker {dead.name} stopped responding; run returned to the queue",
                    payload={"failed_worker": dead.name, "attempt": t.attempts},
                )
            await db.commit()

    # ------------------------------------------------------------------ dispatching
    async def _dispatch_loop(self) -> None:
        while True:
            try:
                await self.dispatch_once()
            except Exception as exc:  # noqa: BLE001
                logger.error("dispatch_error", error=str(exc))
            await asyncio.sleep(0.4)

    async def dispatch_once(self) -> int:
        sent = 0
        async with database.AsyncSessionLocal() as db:
            queued = (await db.execute(
                select(ClusterTask).where(ClusterTask.status == "queued").order_by(ClusterTask.queued_at)
            )).scalars().all()
            for t in queued:
                worker = self.pick(t.strategy or self.strategy)
                if worker is None:
                    break
                # mutual exclusion: only one dispatcher can move this task out of "queued"
                res = await db.execute(
                    update(ClusterTask).where(ClusterTask.id == t.id, ClusterTask.status == "queued").values(
                        status="assigned", worker_id=worker.name, assigned_at=datetime.now(UTC)
                    )
                )
                await db.commit()
                if res.rowcount != 1:
                    continue
                worker.inflight += 1
                try:
                    reply = await worker.rpc("RunAgent", {"run_id": str(t.run_id), "resume": t.attempts > 0})
                    ok = reply.get("accepted", False)
                except Exception:  # noqa: BLE001
                    ok = False
                if ok:
                    sent += 1
                else:
                    worker.inflight = max(worker.inflight - 1, 0)
                    await db.execute(update(ClusterTask).where(ClusterTask.id == t.id).values(
                        status="queued", worker_id=None))
                    await db.commit()
        return sent

    # ------------------------------------------------------------------ API helpers
    async def enqueue(self, db, run_ids: list[tuple[uuid.UUID, str]], batch_id: str, strategy: str) -> None:
        for run_id, kind in run_ids:
            db.add(ClusterTask(run_id=run_id, batch_id=batch_id, strategy=strategy, load_kind=kind,
                               status="queued"))
        await db.commit()

    def set_enabled(self, name: str, enabled: bool) -> bool:
        """Add a standby worker to the pool, or remove one (it finishes its current tasks first)."""
        for w in self.workers:
            if w.name == name:
                w.enabled = enabled
                logger.info("worker_pool_changed", worker=name, enabled=enabled)
                return True
        return False

    async def crash_worker(self, name: str) -> bool:
        for w in self.workers:
            if w.name == name:
                try:
                    await w.rpc("Crash", timeout=2)
                except Exception:  # noqa: BLE001
                    pass
                return True
        return False


_coordinator: Coordinator | None = None


def get_coordinator() -> Coordinator | None:
    """The process-wide coordinator, or None when no workers are configured."""
    global _coordinator
    if _coordinator is None:
        addrs = [a.strip() for a in os.environ.get("CLUSTER_WORKERS", "").split(",") if a.strip()]
        if not addrs:
            return None
        active = os.environ.get("CLUSTER_ACTIVE")
        _coordinator = Coordinator(addrs, int(active) if active else None)
    return _coordinator
