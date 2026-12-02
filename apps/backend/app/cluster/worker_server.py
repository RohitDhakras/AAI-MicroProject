"""A worker: a gRPC server that executes agent runs handed to it by the coordinator.

Run with:  python -m app.cluster.worker_server
Environment: WORKER_NAME, WORKER_PORT (default 50051), WORKER_CAPACITY (default 2).
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
import uuid
from datetime import UTC, datetime

import grpc
from sqlalchemy import select, update

from app.cluster.rpc import METHODS, SERVICE, decode, encode
from app.core import database
from app.core.logging import get_logger
from app.models.agent import AgentRun
from app.models.cluster import ClusterTask
from app.services.agent.orchestrator import Orchestrator
from app.services.agent.schemas import AgentStep
from app.services.agent.trail_logger import TrailLogger

logger = get_logger(__name__)
TERMINAL = {"succeeded", "escalated", "failed", "awaiting_human"}


class WorkerService:
    def __init__(self, name: str, capacity: int = 2, on_crash=None) -> None:
        self.name = name
        # Embedded workers (several inside one server) must not end the whole process on "Crash";
        # they pass a callback that stops just this worker instead.
        self.on_crash = on_crash
        self.capacity = capacity
        self.active: set[str] = set()
        self.completed = 0
        self.started = time.time()
        self._tasks: set[asyncio.Task] = set()
        self._cpu_mark = (time.monotonic(), sum(os.times()[:2]))

    # ------------------------------------------------------------ RPC handlers
    async def RunAgent(self, request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        req = decode(request)
        run_id = str(req["run_id"])
        if run_id in self.active:  # a run may only execute in one place at a time
            return encode({"accepted": False, "reason": "already running here"})
        if len(self.active) >= self.capacity:
            return encode({"accepted": False, "reason": "worker is full"})
        self.active.add(run_id)
        task = asyncio.create_task(self._execute(run_id, bool(req.get("resume"))))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return encode({"accepted": True, "reason": ""})

    def _cpu_percent(self) -> float:
        """CPU used by this worker process since the last report (real measurement)."""
        now, cpu = time.monotonic(), sum(os.times()[:2])
        t0, c0 = self._cpu_mark
        self._cpu_mark = (now, cpu)
        return round(100 * (cpu - c0) / max(now - t0, 1e-6), 1)

    async def GetLoad(self, request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        return encode({"worker": self.name, "active": len(self.active), "capacity": self.capacity,
                       "completed": self.completed, "cpu": self._cpu_percent(),
                       "host": socket.gethostname(), "pid": os.getpid()})

    async def Crash(self, request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        logger.warning("worker_crash_requested", worker=self.name)
        if self.on_crash is not None:
            asyncio.get_running_loop().call_later(0.2, lambda: asyncio.ensure_future(self.on_crash()))
        else:
            asyncio.get_running_loop().call_later(0.2, lambda: os._exit(1))
        return encode({})

    # ------------------------------------------------------------ execution
    async def _execute(self, run_id: str, resume: bool) -> None:
        from app.api.v1.endpoints.agent import _build_ctx

        rid = uuid.UUID(run_id)
        try:
            async with database.AsyncSessionLocal() as db:
                await db.execute(
                    update(ClusterTask).where(ClusterTask.run_id == rid).values(
                        status="running", worker_id=self.name, started_at=datetime.now(UTC)
                    )
                )
                run = (await db.execute(select(AgentRun).where(AgentRun.id == rid))).scalars().first()
                await db.execute(update(AgentRun).where(AgentRun.id == rid).values(status="running"))
                await db.commit()
                await TrailLogger.log(
                    db=db, run_id=rid, event_type="WORKER_STARTED", agent_name=f"Worker {self.name}",
                    source="cluster.worker", summary=f"Worker {self.name} started this run"
                    + (" (resumed after a failure)" if resume else ""),
                    payload={"worker": self.name, "resume": resume},
                )
                plan = None
                artifacts = None
                if resume and run is not None and run.plan:
                    plan = [AgentStep(**d) for d in run.plan]
                    artifacts = dict((run.result_data or {}).get("artifacts", {}))
                ctx = _build_ctx(rid, run.input_data if run else {}, artifacts=artifacts, with_fault=not resume)
                await Orchestrator(db).run(rid, ctx, resume_plan=plan, resume_note="resumed on " + self.name)
                final = (await db.execute(select(AgentRun.status).where(AgentRun.id == rid))).scalar()
                await self._save_summary(db, rid, ctx, final)
                await db.execute(
                    update(ClusterTask).where(ClusterTask.run_id == rid).values(
                        status="done", finished_at=datetime.now(UTC), note=f"run {final}"
                    )
                )
                await db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.error("worker_run_failed", worker=self.name, run_id=run_id, error=str(exc))
            async with database.AsyncSessionLocal() as db:
                await db.execute(
                    update(ClusterTask).where(ClusterTask.run_id == rid).values(
                        status="failed", finished_at=datetime.now(UTC), note=f"{type(exc).__name__}: {exc}"[:200]
                    )
                )
                await db.commit()
        finally:
            self.active.discard(run_id)
            self.completed += 1


    async def _save_summary(self, db, rid: uuid.UUID, ctx, final: str | None) -> None:
        """Keep a short, readable result with the run so the batch table can show it later."""
        a = ctx.artifacts
        row = (await db.execute(select(AgentRun).where(AgentRun.id == rid))).scalars().first()
        if row is None:
            return
        data = dict(row.result_data or {})
        scores = a.get("version_scores") or {}
        before = round(max((float(v) for v in scores.values()), default=0.0), 1) if scores else None
        after = a.get("best_score_pct")
        after = round(float(after), 1) if after is not None else before
        base = a.get("base_version_id")
        gaps = list((data.get("escalation") or {}).get("gaps") or [])
        if not gaps and final != "succeeded":
            gaps = list((a.get("version_gaps") or {}).get(base) or [])
        ing = a.get("ingested") or {}
        data["summary"] = {
            "status": final,
            "target": ctx.target_score_pct,
            "before": before,
            "after": after,
            "met": after is not None and after >= ctx.target_score_pct,
            "resume_used": (a.get("version_labels") or {}).get(base),
            "requirements": a.get("requirement_count"),
            "skills_read": list(ing.get("skills") or [])[:12],
            "projects_read": list(ing.get("projects") or [])[:6],
            "improvements_applied": int((a.get("tailoring") or {}).get("applicable_count") or 0),
            "missing": gaps[:15],
        }
        await db.execute(update(AgentRun).where(AgentRun.id == rid).values(result_data=data))
        await db.commit()


def build_server(service: WorkerService, address: str) -> grpc.aio.Server:
    server = grpc.aio.server()
    handlers = {
        m: grpc.unary_unary_rpc_method_handler(
            getattr(service, m), request_deserializer=lambda b: b, response_serializer=lambda b: b
        )
        for m in METHODS
    }
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(SERVICE, handlers),))
    server.add_insecure_port(address)
    return server


async def main() -> None:
    name = os.environ.get("WORKER_NAME") or socket.gethostname()
    port = int(os.environ.get("WORKER_PORT", "50051"))
    capacity = int(os.environ.get("WORKER_CAPACITY", "2"))
    service = WorkerService(name, capacity)
    server = build_server(service, f"0.0.0.0:{port}")
    await server.start()
    logger.info("worker_started", worker=name, port=port, capacity=capacity)
    mcp_task = asyncio.create_task(serve_local_mcp())
    try:
        await server.wait_for_termination()
    finally:
        mcp_task.cancel()


async def serve_local_mcp() -> None:
    """Each worker runs its own MCP tool server, so the agent's tool calls run on this worker.

    It listens on 127.0.0.1 only (not reachable from other machines); set AGENT_MCP_URL to
    http://127.0.0.1:<WORKER_MCP_PORT>/mcp/ for this worker.
    """
    import uvicorn
    from starlette.applications import Starlette
    from starlette.routing import Mount

    from app.mcp_server.server import create_mcp_server

    mcp_server = create_mcp_server()
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app):
        async with mcp_server.session_manager.run():
            yield

    app = Starlette(routes=[Mount("/mcp", app=mcp_server.streamable_http_app())], lifespan=lifespan)
    port = int(os.environ.get("WORKER_MCP_PORT", "8765"))
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    logger.info("worker_mcp_started", port=port)
    await uvicorn.Server(config).serve()


if __name__ == "__main__":
    asyncio.run(main())
