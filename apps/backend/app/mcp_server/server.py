"""ResumeForge MCP server (Model Context Protocol).

One server, two groups of tools:

1. Agent pipeline tools (internal) - the seven tools the Career Agent's Executor calls:
   parse_jd, score_candidate_versions, select_base_version, ingest_resume, tailor_resume,
   apply_suggestions, verify_match. They only run for a caller that sends the internal token
   header, and only for a run that is currently running. The run's job, person and target are
   always read from the database, never taken from the caller.

2. ResumeForge tools for any MCP client (Claude Desktop, MCP Inspector, ...):
   read:  list_jobs, list_resumes, get_run, get_run_trail, get_tailored_resume
   write: add_job, start_tailoring_run, answer_run
   Writes need confirm=true, are rate limited, length checked and written to the log.

Served over streamable HTTP at /mcp/ by the backend (and by every worker on port 8765).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import uuid
from typing import Any

import structlog
from fastapi import HTTPException
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from sqlalchemy import select

from app.core import database
from app.core.config import get_settings
from app.services.guardrails import SlidingWindowLimiter
from app.services.profile_service import DEFAULT_USER_ID

logger = structlog.get_logger(__name__)

INTERNAL_HEADER = "x-resumeforge-internal"
PIPELINE_TOOLS = (
    "parse_jd",
    "score_candidate_versions",
    "select_base_version",
    "ingest_resume",
    "tailor_resume",
    "apply_suggestions",
    "verify_match",
)

_write_limiter = SlidingWindowLimiter(get_settings().MCP_WRITE_LIMIT_PER_MINUTE, 60.0)
_background: set[asyncio.Task] = set()  # keep references to runs started from MCP


# --------------------------------------------------------------------------- helpers


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _header(ctx: Context | None, name: str) -> str | None:
    try:
        request = ctx.request_context.request  # starlette Request on HTTP transport
        return request.headers.get(name) if request is not None else None
    except Exception:  # noqa: BLE001 - stdio / tests have no request
        return None


def _is_internal(ctx: Context | None) -> bool:
    sent = _header(ctx, INTERNAL_HEADER) or ""
    return hmac.compare_digest(sent, get_settings().MCP_INTERNAL_TOKEN)


def _caller(ctx: Context | None) -> uuid.UUID:
    """The signed-in person behind an MCP call: the user in a Bearer token, else the local demo user."""
    from app.core.security import decode_access_token

    auth = _header(ctx, "authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() == "bearer" and token:
        user_id = decode_access_token(token)
        if user_id:
            return user_id
    return DEFAULT_USER_ID


def _client_key(ctx: Context | None) -> str:
    try:
        return str(ctx.client_id or "mcp-client")
    except Exception:  # noqa: BLE001
        return "mcp-client"


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ValueError(f"{what} must be a valid id") from None


def _guard_write(ctx: Context | None, action: str, confirm: bool, preview: dict[str, Any]) -> dict[str, Any] | None:
    """Common checks for write tools. Returns a reply to send back, or None to go ahead."""
    if not confirm:
        return {"needs_confirmation": True, "would_do": action, **preview,
                "message": "Nothing was changed. Call the tool again with confirm=true to do this."}
    if not _write_limiter.allow(_client_key(ctx)):
        return {"error": "rate_limited", "message": "Too many changes in the last minute. Try again shortly."}
    logger.info("mcp_write", action=action, client=_client_key(ctx), **{k: str(v)[:80] for k, v in preview.items()})
    return None


def _http_error(exc: HTTPException) -> dict[str, Any]:
    return {"error": f"http_{exc.status_code}", "message": str(exc.detail)}


# --------------------------------------------------------------------------- internal pipeline tools


async def run_pipeline_tool(tool: str, run_id: str, artifacts: dict[str, Any], internal: bool) -> dict[str, Any]:
    """Run one agent tool for a running run, in its own database session."""
    from app.api.v1.endpoints.agent import _build_ctx
    from app.models.agent import AgentRun
    from app.services.agent import tools as agent_tools

    if not internal:
        return {"error": "forbidden", "message": "This tool is only available to the ResumeForge agent."}
    if tool not in PIPELINE_TOOLS:
        return {"error": "unknown_tool", "message": tool}
    rid = _uuid(run_id, "run_id")
    async with database.AsyncSessionLocal() as db:
        run = (await db.execute(select(AgentRun).where(AgentRun.id == rid))).scalars().first()
        if run is None:
            return {"error": "invalid_input", "message": "run not found"}
        if run.status != "running":
            return {"error": "invalid_input", "message": f"run is '{run.status}', not running"}
        # job, person and target come from the stored run, never from the caller
        params = {"user_id": str(run.user_id), **(run.input_data or {})}
        rc = _build_ctx(rid, params, artifacts=dict(artifacts or {}), with_fault=False)
        rc.db = db
        try:
            data = await getattr(agent_tools, tool)(rc)
            await db.commit()
        except ValueError as exc:
            await db.rollback()
            return {"error": "invalid_input", "message": str(exc)[:500]}
        except Exception as exc:  # noqa: BLE001 - a tool failure is reported, not raised
            await db.rollback()
            return {"error": "execution_exception", "message": f"{type(exc).__name__}: {exc}"[:500]}
        return {"data": _json_safe(data or {}), "artifacts": _json_safe(rc.artifacts)}


def _pipeline_handler(name: str):
    async def handler(run_id: str, artifacts: dict[str, Any], ctx: Context) -> dict[str, Any]:
        return await run_pipeline_tool(name, run_id, artifacts, _is_internal(ctx))

    return handler


# --------------------------------------------------------------------------- read tools


async def list_jobs(ctx: Context) -> dict[str, Any]:
    """List the stored job descriptions (id, title, company)."""
    from app.models.job_description import JobDescription

    async with database.AsyncSessionLocal() as db:
        rows = (await db.execute(select(JobDescription).where(JobDescription.user_id == _caller(ctx))
                                 .order_by(JobDescription.created_at.desc()).limit(100))).scalars().all()
        return {"jobs": [{"id": str(j.id), "title": j.title, "company": j.company, "location": j.location} for j in rows]}


async def list_resumes(ctx: Context) -> dict[str, Any]:
    """List the person's resumes and their versions (ids are used as base_resume_version_id)."""
    from app.services.resume_service import ResumeService

    async with database.AsyncSessionLocal() as db:
        resumes = await ResumeService(db).list_resumes(_caller(ctx))
        return {"resumes": [{
            "id": str(r.id), "title": r.title,
            "versions": [{"id": str(v.id), "version": v.version_number, "summary": v.change_summary} for v in r.versions],
        } for r in resumes]}


async def get_run(ctx: Context, run_id: str) -> dict[str, Any]:
    """Status of a tailoring run: plan steps, best score, and what it needs from the person if paused."""
    from app.models.agent import AgentRun

    rid = _uuid(run_id, "run_id")
    async with database.AsyncSessionLocal() as db:
        run = (await db.execute(select(AgentRun).where(AgentRun.id == rid, AgentRun.user_id == _caller(ctx)))).scalars().first()
        if run is None:
            return {"error": "not_found", "message": "run not found"}
        state = run.result_data or {}
        esc = state.get("escalation") if run.status == "awaiting_human" else None
        return _json_safe({
            "id": run.id, "status": run.status, "best_score_pct": run.best_score_pct,
            "target_score_pct": (run.input_data or {}).get("target_score_pct"),
            "steps": [{"tool": s.get("tool"), "status": s.get("status"), "attempts": s.get("attempt_count")} for s in (run.plan or [])],
            "waiting_for_person": bool(esc),
            "missing": (esc or {}).get("gaps"),
            "closest_score_pct": (esc or {}).get("closest_score_pct"),
            "applied_resume_version_id": run.applied_resume_version_id,
        })


async def get_run_trail(ctx: Context, run_id: str, limit: int = 30) -> dict[str, Any]:
    """The decisions the agent made in a run, newest last (at most 100)."""
    from app.models.agent import AgentEvent, AgentRun

    rid = _uuid(run_id, "run_id")
    limit = max(1, min(int(limit), 100))
    async with database.AsyncSessionLocal() as db:
        owner = (await db.execute(select(AgentRun.id).where(AgentRun.id == rid, AgentRun.user_id == _caller(ctx)))).first()
        if owner is None:
            return {"error": "not_found", "message": "run not found"}
        events = (await db.execute(select(AgentEvent).where(AgentEvent.run_id == rid)
                                   .order_by(AgentEvent.created_at.desc()).limit(limit))).scalars().all()
        return {"events": [{"type": e.event_type, "by": e.agent_name, "summary": e.summary,
                            "at": e.created_at.isoformat() if e.created_at else None} for e in reversed(events)]}


async def get_tailored_resume(ctx: Context, run_id: str) -> dict[str, Any]:
    """Text of the resume version the run produced."""
    from app.models.agent import AgentRun
    from app.models.resume_version import ResumeVersion
    from app.services.diff_service import diff_service

    rid = _uuid(run_id, "run_id")
    async with database.AsyncSessionLocal() as db:
        run = (await db.execute(select(AgentRun).where(AgentRun.id == rid, AgentRun.user_id == _caller(ctx)))).scalars().first()
        if run is None:
            return {"error": "not_found", "message": "run not found"}
        if not run.applied_resume_version_id:
            return {"error": "not_ready", "message": f"no tailored resume yet (run is '{run.status}')"}
        rv = await db.get(ResumeVersion, uuid.UUID(str(run.applied_resume_version_id)))
        if rv is None:
            return {"error": "not_found", "message": "resume version not found"}
        text = rv.extracted_text or diff_service.render_snapshot_to_text(rv.structured_snapshot or {})
        return {"version_id": str(rv.id), "version": rv.version_number, "best_score_pct": run.best_score_pct, "text": text}


async def review_resume_versions(ctx: Context, resume_id: str, base_version_id: str, compare_version_id: str,
                                 job_id: str | None = None) -> dict[str, Any]:
    """Compare two versions of a resume: which is better for a job, what each change did, and any line the profile does not back up (possible hallucination)."""
    from app.services.version_review import VersionReviewAgent, VersionReviewError

    async with database.AsyncSessionLocal() as db:
        try:
            result = await VersionReviewAgent(db).review(
                user_id=_caller(ctx),
                resume_id=_uuid(resume_id, "resume_id"),
                base_version_id=_uuid(base_version_id, "base_version_id"),
                compare_version_id=_uuid(compare_version_id, "compare_version_id"),
                job_id=_uuid(job_id, "job_id") if job_id else None,
            )
        except VersionReviewError as exc:
            return {"error": "bad_request", "message": str(exc)}
        return _json_safe(result)


# --------------------------------------------------------------------------- write tools (guarded)


async def add_job(ctx: Context, title: str, text: str, company: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Store a new job description. Needs confirm=true."""
    from pydantic import ValidationError

    from app.schemas.job import JobCreate
    from app.services.job_service import JobService

    try:
        payload = JobCreate(title=title.strip()[:300] or None, company=(company or None), raw_text=text)
    except ValidationError as exc:
        return {"error": "invalid_input", "message": "; ".join(e["msg"] for e in exc.errors())[:300]}
    stop = _guard_write(ctx, "add_job", confirm, {"title": payload.title, "company": payload.company, "characters": len(text)})
    if stop:
        return stop
    async with database.AsyncSessionLocal() as db:
        job = await JobService(db).create_job(payload, _caller(ctx))
        return {"id": str(job.id), "title": job.title, "company": job.company}


async def start_tailoring_run(ctx: Context, job_id: str, target_score_pct: int = 70, base_resume_version_id: str | None = None,
                              confirm: bool = False) -> dict[str, Any]:
    """Start the Career Agent for a job. Needs confirm=true. Follow it with get_run."""
    from app.api.v1.endpoints.agent import background_agent_task, start_agent_run

    payload: dict[str, Any] = {"job_id": job_id, "target_score_pct": target_score_pct}
    if base_resume_version_id:
        payload["base_resume_version_id"] = base_resume_version_id
    stop = _guard_write(ctx, "start_tailoring_run", confirm, {"job_id": job_id, "target_score_pct": target_score_pct})
    if stop:
        return stop
    async with database.AsyncSessionLocal() as db:
        try:
            run, run_ctx = await start_agent_run(db, _caller(ctx), payload)
        except HTTPException as exc:
            return _http_error(exc)
    task = asyncio.create_task(background_agent_task(run.id, run_ctx))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {"run_id": str(run.id), "status": "running"}


async def answer_run(ctx: Context, run_id: str, action: str, confirm: bool = False) -> dict[str, Any]:
    """Answer a run that is waiting for the person: evidence_added, accept_gap or abort. Needs confirm=true."""
    from app.api.v1.endpoints.agent import answer_agent_run, background_agent_task

    if action not in ("evidence_added", "accept_gap", "abort"):
        return {"error": "invalid_input", "message": "action must be evidence_added, accept_gap or abort"}
    stop = _guard_write(ctx, "answer_run", confirm, {"run_id": run_id, "action": action})
    if stop:
        return stop
    async with database.AsyncSessionLocal() as db:
        try:
            status, job = await answer_agent_run(db, _caller(ctx), _uuid(run_id, "run_id"), action)
        except HTTPException as exc:
            return _http_error(exc)
    if job:
        task = asyncio.create_task(background_agent_task(*job))
        _background.add(task)
        task.add_done_callback(_background.discard)
    return {"run_id": run_id, "status": status}


# --------------------------------------------------------------------------- server factory


def create_mcp_server() -> FastMCP:
    """Build a ResumeForge MCP server with all tools registered (one per app instance)."""
    server = FastMCP(
        name="resumeforge",
        instructions=(
            "ResumeForge tailors a resume to a job using only facts from the person's own profile and "
            "resume. Use list_jobs / list_resumes to find ids, start_tailoring_run to start, get_run to "
            "follow progress, answer_run when the run is waiting for the person, and "
            "get_tailored_resume for the result. Write tools need confirm=true."
        ),
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        # Guardrail: only accept requests addressed to this machine or the compose service names
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "backend", "backend:*",
                           "resumeforge-backend", "resumeforge-backend:*", "testserver"],
            allowed_origins=["http://localhost:*", "http://127.0.0.1:*"],
        ),
    )

    for name in PIPELINE_TOOLS:
        server.add_tool(
            _pipeline_handler(name),
            name=name,
            description=f"[internal] Career Agent step '{name}'. Only callable by the ResumeForge agent.",
            annotations=ToolAnnotations(title=f"Agent step: {name}", readOnlyHint=False, openWorldHint=False),
        )
    server.add_tool(list_jobs, annotations=ToolAnnotations(title="List jobs", readOnlyHint=True, openWorldHint=False))
    server.add_tool(list_resumes, annotations=ToolAnnotations(title="List resumes", readOnlyHint=True, openWorldHint=False))
    server.add_tool(get_run, annotations=ToolAnnotations(title="Get run", readOnlyHint=True, openWorldHint=False))
    server.add_tool(get_run_trail, annotations=ToolAnnotations(title="Get run trail", readOnlyHint=True, openWorldHint=False))
    server.add_tool(get_tailored_resume, annotations=ToolAnnotations(title="Get tailored resume", readOnlyHint=True, openWorldHint=False))
    server.add_tool(review_resume_versions, annotations=ToolAnnotations(title="Review resume versions", readOnlyHint=True, openWorldHint=False))
    server.add_tool(add_job, annotations=ToolAnnotations(title="Add job", readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    server.add_tool(start_tailoring_run, annotations=ToolAnnotations(title="Start tailoring run", readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    server.add_tool(answer_run, annotations=ToolAnnotations(title="Answer a paused run", readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    return server


mcp = create_mcp_server()
