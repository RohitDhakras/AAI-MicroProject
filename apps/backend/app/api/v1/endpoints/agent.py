"""Agent API endpoints (mounted at /api/v1/agent).

The API only starts runs, reports on them and relays the human's answer to an
escalation.  All planning and decision-making lives in app/services/agent/.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.dependencies import get_current_user_id
from app.models.agent import AgentEvent, AgentRun
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.resume_version import ResumeVersion
from app.services.agent.orchestrator import Orchestrator
from app.services.agent.schemas import AgentStep, RunContext
from app.services.agent.trail_logger import TrailLogger
from app.services.guardrails import clean_run_payload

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
        **({"user_id": str(params["user_id"])} if params.get("user_id") else {}),
        base_resume_version_id=params.get("base_resume_version_id"),
        target_score_pct=int(params.get("target_score_pct", 80)),
        auto_finish=bool(params.get("auto_finish", False)),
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


async def start_agent_run(db: AsyncSession, user_id: uuid.UUID, payload: dict[str, Any]) -> tuple[AgentRun, RunContext]:
    """Validate a start request (guardrails) and create the run. Used by the REST API and by MCP."""
    s = get_settings()
    payload = clean_run_payload(payload)  # allow-list: callers cannot set user_id, auto_finish, ...
    try:
        job_uuid = uuid.UUID(str(payload.get("job_id", "")))
    except ValueError:
        raise HTTPException(status_code=422, detail="job_id must be a valid UUID") from None
    target = payload.get("target_score_pct", 80)
    if not isinstance(target, int) or isinstance(target, bool) or not 1 <= target <= 100:
        raise HTTPException(status_code=422, detail="target_score_pct must be an integer 1-100")
    if payload.get("fault_injection") and not s.AGENT_FAULT_INJECTION_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Fault injection is disabled (set AGENT_FAULT_INJECTION_ENABLED=true)",
        )
    # ownership: the job and the chosen resume version must belong to the caller
    job = (await db.execute(select(JobDescription.id).where(
        JobDescription.id == job_uuid, JobDescription.user_id == user_id))).first()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    base = payload.get("base_resume_version_id")
    if base:
        try:
            base_uuid = uuid.UUID(str(base))
        except ValueError:
            raise HTTPException(status_code=422, detail="base_resume_version_id must be a valid UUID") from None
        owned = (await db.execute(
            select(ResumeVersion.id).join(Resume, Resume.id == ResumeVersion.resume_id)
            .where(ResumeVersion.id == base_uuid, Resume.user_id == user_id))).first()
        if owned is None:
            raise HTTPException(status_code=404, detail="Resume version not found")
    # limit how many runs one person can have going at once
    active = (await db.execute(select(func.count(AgentRun.id)).where(
        AgentRun.user_id == user_id, AgentRun.status == "running"))).scalar() or 0
    if active >= s.AGENT_MAX_ACTIVE_RUNS_PER_USER:
        raise HTTPException(status_code=429, detail=f"Too many runs in progress (limit {s.AGENT_MAX_ACTIVE_RUNS_PER_USER})")

    # whose profile and resumes the agent works on: always the authenticated caller, set here on the server
    payload["user_id"] = str(user_id)
    run = AgentRun(user_id=user_id, status="running", input_data=payload)
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run, _build_ctx(run.id, payload)


@router.post("/runs", response_model=dict[str, Any])
async def create_run(
    background_tasks: BackgroundTasks,
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """Start an agent run: reach `target_score_pct` for a job with truthful edits only."""
    run, ctx = await start_agent_run(db, user_id, payload)
    background_tasks.add_task(background_agent_task, run.id, ctx)
    return {"id": run.id, "status": run.status}


@router.get("/runs", response_model=list[dict[str, Any]])
async def get_runs(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """List the person's own Career Agent runs, newest first (batch tasks from the scheduler are left out)."""
    from app.models.cluster import ClusterTask

    result = await db.execute(
        select(AgentRun)
        .where(AgentRun.user_id == user_id, ~select(ClusterTask.id).where(ClusterTask.run_id == AgentRun.id).exists())
        .order_by(AgentRun.created_at.desc())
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


async def answer_agent_run(
    db: AsyncSession, user_id: uuid.UUID, run_id: uuid.UUID, action: Any
) -> tuple[str, tuple | None]:
    """Apply a person's answer to a paused run. Returns (new status, background job args or None)."""
    run = await _get_run(db, run_id, user_id)
    if action not in ("evidence_added", "accept_gap", "abort"):
        raise HTTPException(status_code=422, detail="action must be evidence_added, accept_gap or abort")
    if run.status != "awaiting_human":
        raise HTTPException(status_code=409, detail=f"Run is '{run.status}', not awaiting a human answer")
    state = dict(run.result_data or {})
    # kept in the run's working memory, which the agent saves with every step
    rounds = int((state.get("artifacts") or {}).get("human_rounds", 0))
    if action == "evidence_added" and rounds >= get_settings().AGENT_MAX_HUMAN_ROUNDS:
        raise HTTPException(
            status_code=409,
            detail=f"This run has already been retried {rounds} times; accept the best result or start a new run",
        )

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
        state["human_decision"] = action
        await db.execute(
            update(AgentRun)
            .where(AgentRun.id == run.id)
            .values(status=final, result_data=state, finished_at=datetime.now(UTC))
        )
        await db.commit()
        return final, None

    # evidence_added: keep completed work, redo tailoring -> apply -> verify.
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
    artifacts["human_rounds"] = rounds + 1
    state["artifacts"] = artifacts
    ctx = _build_ctx(run.id, {"user_id": str(run.user_id), **(run.input_data or {})}, artifacts=artifacts, with_fault=False)
    await db.execute(update(AgentRun).where(AgentRun.id == run.id).values(status="running", result_data=state))
    await db.commit()
    return "running", (
        run.id, ctx, plan, "Human added evidence; keeping completed steps, redoing tailoring -> apply -> verify",
    )


@router.post("/runs/{id}/respond", response_model=dict[str, Any])
async def respond_to_run(
    id: uuid.UUID,
    payload: dict[str, Any],
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
):
    """Answer an escalation: evidence_added | accept_gap | abort."""
    status, job = await answer_agent_run(db, user_id, id, payload.get("action"))
    if job:
        background_tasks.add_task(background_agent_task, *job)
    return {"status": status}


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
