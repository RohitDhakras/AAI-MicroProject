"""Agent API endpoints (mounted at /api/v1/agent).

The API only starts runs, reports on them and relays the human's answer to an
escalation.  All planning and decision-making lives in app/services/agent/.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.dependencies import get_current_user_id
from app.models.agent import AgentEvent, AgentRun
from app.models.job_description import JobDescription
from app.services.agent.orchestrator import Orchestrator
from app.services.agent.schemas import AgentStep, RunContext
from app.services.agent.trail_logger import TrailLogger

router = APIRouter()

TOOLS = [
    "parse_jd",
    "score_candidate_versions",
    "select_base_version",
    "ingest_resume",
    "tailor_resume",
    "apply_suggestions",
    "verify_match",
]
FAULT_MODES = ["timeout", "error", "empty", "low_confidence", "unsupported_claim"]

# Steps that must be redone when the human says new evidence was added.
_REDO_AFTER_EVIDENCE = {"tailor_resume", "apply_suggestions", "verify_match"}


def _build_ctx(run_id: uuid.UUID, params: dict[str, Any], *, artifacts: dict[str, Any] | None = None,
               with_fault: bool = True) -> RunContext:
    s = get_settings()
    return RunContext(
        run_id=str(run_id),
        job_id=str(params.get("job_id", "")),
        base_resume_version_id=params.get("base_resume_version_id"),
        target_score_pct=int(params.get("target_score_pct", 80)),
        fault_injection=params.get("fault_injection") if with_fault else None,
        artifacts=artifacts or {},
        max_attempts_per_step=s.AGENT_MAX_ATTEMPTS_PER_STEP,
        max_reroutes_per_step=s.AGENT_MAX_REROUTES_PER_STEP,
        base_version_score_threshold=s.AGENT_BASE_VERSION_SCORE_THRESHOLD,
    )


async def background_agent_task(
    run_id: uuid.UUID,
    ctx: RunContext,
    resume_plan: list[AgentStep] | None = None,
    note: str = "",
) -> None:
    """Run the agent in the background on its own DB session."""
    async with AsyncSessionLocal() as db:
        try:
            await Orchestrator(db).run(run_id, ctx, resume_plan=resume_plan, resume_note=note)
        except Exception as exc:  # noqa: BLE001 - never leave a run stuck in "running"
            await db.rollback()
            await TrailLogger.log(
                db=db,
                run_id=run_id,
                event_type="ERROR",
                agent_name="Orchestrator",
                source="app.services.agent.orchestrator",
                summary=f"Unhandled {type(exc).__name__}: {exc}",
                payload={"error": str(exc)},
            )
            await db.execute(
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(status="failed", finished_at=datetime.now(UTC))
            )
            await db.commit()


def _run_summary(r: AgentRun) -> dict[str, Any]:
    params = r.input_data or {}
    return {
        "id": r.id,
        "status": r.status,
        "job_id": params.get("job_id"),
        "target_score_pct": params.get("target_score_pct", 80),
        "best_score_pct": r.best_score_pct,
        "applied_resume_version_id": r.applied_resume_version_id,
        "created_at": r.created_at,
        "finished_at": r.finished_at,
    }


async def _get_run(db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID) -> AgentRun:
    result = await db.execute(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id))
    run = result.scalars().first()
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.post("/runs", response_model=dict[str, Any])
async def create_run(
    background_tasks: BackgroundTasks,
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """Start an agent run: reach `target_score_pct` for a job with truthful edits only."""
    try:
        job_uuid = uuid.UUID(str(payload.get("job_id", "")))
    except ValueError:
        raise HTTPException(status_code=422, detail="job_id must be a valid UUID") from None
    target = payload.get("target_score_pct", 80)
    if not isinstance(target, int) or not 1 <= target <= 100:
        raise HTTPException(status_code=422, detail="target_score_pct must be an integer 1-100")
    if payload.get("fault_injection") and not get_settings().AGENT_FAULT_INJECTION_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Fault injection is disabled (set AGENT_FAULT_INJECTION_ENABLED=true)",
        )
    job = (await db.execute(select(JobDescription.id).where(JobDescription.id == job_uuid))).first()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    run = AgentRun(user_id=user_id, status="running", input_data=payload)
    db.add(run)
    await db.commit()
    await db.refresh(run)

    ctx = _build_ctx(run.id, payload)
    background_tasks.add_task(background_agent_task, run.id, ctx)
    return {"id": run.id, "status": run.status}


@router.get("/runs", response_model=list[dict[str, Any]])
async def get_runs(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """List runs, newest first."""
    result = await db.execute(
        select(AgentRun).where(AgentRun.user_id == user_id).order_by(AgentRun.created_at.desc())
    )
    return [_run_summary(r) for r in result.scalars().all()]


@router.get("/runs/{id}", response_model=dict[str, Any])
async def get_run(
    id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """Run details: status, live plan, best score and any pending escalation."""
    run = await _get_run(db, id, user_id)
    state = run.result_data or {}
    out = _run_summary(run)
    out.update(
        {
            "input_data": run.input_data,
            "plan": run.plan or [],
            "pending_escalation": state.get("escalation") if run.status == "awaiting_human" else None,
            "result_data": state,
        }
    )
    return out


@router.get("/runs/{id}/events", response_model=list[dict[str, Any]])
async def get_run_events(
    id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """The full reasoning trail of a run, in order."""
    await _get_run(db, id, user_id)
    result = await db.execute(
        select(AgentEvent).where(AgentEvent.run_id == id).order_by(AgentEvent.created_at)
    )
    return [
        {
            "seq": i,
            "event_type": e.event_type,
            "agent_name": e.agent_name,
            "source": e.source,
            "summary": e.summary,
            "payload": e.payload,
            "created_at": e.created_at,
        }
        for i, e in enumerate(result.scalars().all(), start=1)
    ]


@router.post("/runs/{id}/respond", response_model=dict[str, Any])
async def respond_to_run(
    id: uuid.UUID,
    payload: dict[str, Any],
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """Answer an escalation: evidence_added | accept_gap | abort."""
    run = await _get_run(db, id, user_id)
    action = payload.get("action")
    if action not in ("evidence_added", "accept_gap", "abort"):
        raise HTTPException(status_code=422, detail="action must be evidence_added, accept_gap or abort")
    if run.status != "awaiting_human":
        raise HTTPException(status_code=409, detail=f"Run is '{run.status}', not awaiting a human answer")

    await TrailLogger.log(
        db=db,
        run_id=run.id,
        event_type="HUMAN_RESPONSE",
        agent_name="Human",
        source="api.agent.respond",
        summary=f"Human answered the escalation: {action}",
        payload={"action": action},
    )

    if action in ("accept_gap", "abort"):
        final = "succeeded" if action == "accept_gap" else "escalated"
        state = dict(run.result_data or {})
        state["human_decision"] = action
        await db.execute(
            update(AgentRun)
            .where(AgentRun.id == run.id)
            .values(status=final, result_data=state, finished_at=datetime.now(UTC))
        )
        await db.commit()
        return {"status": final}

    # evidence_added: keep completed work, redo tailoring -> apply -> verify.
    state = run.result_data or {}
    plan = [AgentStep(**d) for d in (run.plan or [])]
    for step in plan:
        if step.status in ("superseded",):
            continue
        if step.tool in _REDO_AFTER_EVIDENCE or step.status != "achieved":
            step.status = "pending"
            step.attempt_count = 0
            step.reroute_count = 0
    artifacts = dict(state.get("artifacts", {}))
    artifacts.pop("current_version_id", None)  # re-tailor from the original resume, not on top of the last attempt
    ctx = _build_ctx(run.id, run.input_data or {}, artifacts=artifacts, with_fault=False)
    await db.execute(update(AgentRun).where(AgentRun.id == run.id).values(status="running"))
    await db.commit()
    background_tasks.add_task(
        background_agent_task,
        run.id,
        ctx,
        plan,
        "Human added evidence; keeping completed steps, redoing tailoring -> apply -> verify",
    )
    return {"status": "running"}


@router.get("/config", response_model=dict[str, Any])
async def get_config():
    """Agent configuration for the demo UI."""
    s = get_settings()
    return {
        "fault_injection_enabled": s.AGENT_FAULT_INJECTION_ENABLED,
        "tools": TOOLS,
        "fault_modes": FAULT_MODES,
        "max_attempts_per_step": s.AGENT_MAX_ATTEMPTS_PER_STEP,
        "max_reroutes_per_step": s.AGENT_MAX_REROUTES_PER_STEP,
        "max_iterations": s.AGENT_MAX_ITERATIONS,
    }
