"""Cluster API (mounted at /api/v1/cluster): submit batches, watch workers and tasks."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cluster.coordinator import STRATEGIES, get_coordinator
from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.models.agent import AgentRun
from app.models.cluster import ClusterTask
from app.models.job_description import JobDescription
from app.models.resume import Resume
from app.models.user import User
from app.schemas.job import JobCreate
from app.schemas.resume import ResumeCreate
from app.services.extractor import get_extractor
from app.services.job_service import JobService
from app.services.storage import LocalStorageProvider
from app.services.resume_service import ResumeService

router = APIRouter()

MAX_BULK_FILES = 50
MAX_FILE_BYTES = 10 * 1024 * 1024


def _owned_runs(user_id: uuid.UUID):
    """Runs the caller may see in batch mode: their own and their students'."""
    return (
        select(AgentRun.id)
        .join(User, User.id == AgentRun.user_id)
        .where((User.managed_by == user_id) | (AgentRun.user_id == user_id))
    )


def _need_cluster():
    c = get_coordinator()
    if c is None:
        raise HTTPException(status_code=503, detail="No workers configured (set CLUSTER_WORKERS)")
    return c


@router.get("/workers")
async def workers() -> dict[str, Any]:
    c = get_coordinator()
    if c is None:
        return {"configured": False, "strategy": None, "strategies": list(STRATEGIES), "workers": []}
    return {"configured": True, "strategy": c.strategy, "strategies": list(STRATEGIES),
            "workers": [w.snapshot() for w in c.workers]}


@router.post("/strategy")
async def set_strategy(payload: dict[str, Any]) -> dict[str, Any]:
    c = _need_cluster()
    if payload.get("strategy") not in STRATEGIES:
        raise HTTPException(status_code=422, detail=f"strategy must be one of {STRATEGIES}")
    c.strategy = payload["strategy"]
    return {"strategy": c.strategy}


@router.post("/workers/{name}/pool")
async def set_pool(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Add a worker to the scheduling pool (enabled=true) or remove it (enabled=false)."""
    c = _need_cluster()
    if not c.set_enabled(name, bool(payload.get("enabled"))):
        raise HTTPException(status_code=404, detail="Unknown worker")
    return {"worker": name, "enabled": bool(payload.get("enabled"))}


@router.post("/workers/{name}/crash")
async def crash_worker(name: str) -> dict[str, Any]:
    """Demo only: make a worker exit, as if its machine failed."""
    c = _need_cluster()
    if not await c.crash_worker(name):
        raise HTTPException(status_code=404, detail="Unknown worker")
    return {"crashed": name}


@router.get("/students")
async def students(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[dict[str, Any]]:
    """The caller's students (added in batch mode) who have at least one resume."""
    rows = (await db.execute(
        select(User.id, User.full_name, func.count(Resume.id), func.min(Resume.title))
        .join(Resume, Resume.user_id == User.id)
        .where(User.managed_by == user_id).group_by(User.id, User.full_name).order_by(func.min(Resume.created_at))
    )).all()
    return [{"id": str(uid), "name": name, "resumes": n, "resume": title} for uid, name, n, title in rows]


async def _create_student(db: AsyncSession, name: str, fname: str, data: bytes, owner: uuid.UUID) -> uuid.UUID:
    uid = uuid.uuid4()
    db.add(User(id=uid, email=f"student-{uid.hex[:10]}@placement.local", full_name=name.strip() or "Student",
                role="CANDIDATE", is_active=True, managed_by=owner))
    await db.commit()
    svc = ResumeService(db)
    resume = await svc.create_resume(ResumeCreate(title=fname.rsplit(".", 1)[0]), uid)
    await svc.upload_and_process_version(resume_id=resume.id, file_bytes=data, filename=fname, user_id=uid)
    return uid


def _name_from_text(text: str, fname: str) -> str:
    """The student's name is the first line of the resume; fall back to the file name."""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        words = line.split()
        if 1 < len(words) <= 4 and all(w.replace(".", "").replace("-", "").replace("'", "").isalpha() for w in words):
            return line.title() if line.isupper() else line
        break
    return _name_from_file(fname)


def _name_from_file(fname: str) -> str:
    stem = fname.rsplit(".", 1)[0]
    for word in ("_Resume", "_resume", "_CV", "_cv", " Resume", " resume"):
        stem = stem.replace(word, "")
    return stem.replace("_", " ").replace("-", " ").strip() or "Student"


@router.post("/students")
async def add_student(
    name: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Register a student with their own resume file (PDF or Word)."""
    fname = file.filename or "resume.pdf"
    if not fname.lower().endswith((".pdf", ".docx")):
        raise HTTPException(status_code=400, detail="Only .pdf and .docx files are accepted.")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    uid = await _create_student(db, name, fname, data, user_id)
    return {"id": str(uid), "name": name.strip()}


@router.post("/students/bulk")
async def add_students_bulk(
    files: list[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Add many students at once; each student's name comes from their resume."""
    if len(files) > MAX_BULK_FILES:
        raise HTTPException(status_code=413, detail=f"At most {MAX_BULK_FILES} files at once")
    have = {n.lower() for (n,) in (await db.execute(select(User.full_name).where(User.managed_by == user_id))).all()}
    added: list[str] = []
    skipped: list[str] = []
    for f in files:
        fname = f.filename or "resume.pdf"
        data = await f.read()
        if not data or not fname.lower().endswith((".pdf", ".docx")):
            skipped.append(fname)
            continue
        try:
            name = _name_from_text(get_extractor(fname).extract(data), fname)
        except Exception:  # noqa: BLE001
            name = _name_from_file(fname)
        if name.lower() in have:
            skipped.append(name)
            continue
        try:
            await _create_student(db, name, fname, data, user_id)
            have.add(name.lower())
            added.append(name)
        except Exception:  # noqa: BLE001 - one bad file must not stop the rest
            await db.rollback()
            skipped.append(name)
    return {"added": added, "skipped": skipped}


@router.post("/jobs/bulk")
async def add_jobs_bulk(
    files: list[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Add many job descriptions at once from PDF or Word files (title and company are read from the text)."""
    if len(files) > MAX_BULK_FILES:
        raise HTTPException(status_code=413, detail=f"At most {MAX_BULK_FILES} files at once")
    svc = JobService(db)
    existing = {((j.title or "").lower(), (j.company or "").lower())
                for j in (await db.execute(select(JobDescription).where(JobDescription.user_id == user_id))).scalars()}
    added: list[str] = []
    skipped: list[str] = []
    for f in files:
        fname = f.filename or "job.pdf"
        data = await f.read()
        try:
            text = get_extractor(fname).extract(data)
        except Exception:  # noqa: BLE001
            skipped.append(fname)
            continue
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
        if not lines or not (20 <= len(text) <= get_settings().JD_MAX_CHARS) or len(data) > MAX_FILE_BYTES:
            skipped.append(fname)
            continue
        title = lines[0][:200]
        company = location = None
        if len(lines) > 1 and "|" in lines[1]:
            parts = [p.strip() for p in lines[1].split("|")]
            company, location = parts[0], (parts[1] if len(parts) > 1 else None)
        if (title.lower(), (company or "").lower()) in existing:
            skipped.append(title)
            continue
        try:  # keep the uploaded file itself, not just its text
            stored = await LocalStorageProvider().upload(data, fname, user_id)
        except Exception:  # noqa: BLE001 - the text is what matters; a storage problem must not block the job
            stored = None
        await svc.create_job(JobCreate(title=title, company=company, location=location, raw_text=text,
                                       source_url=stored), user_id)
        existing.add((title.lower(), (company or "").lower()))
        added.append(title)
    return {"added": added, "skipped": skipped}


@router.post("/batch")
async def submit_batch(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Create N applications over the chosen jobs and queue them for the workers."""
    c = _need_cluster()
    # One task per application: a student applying to one job.
    apps = payload.get("applications") or []
    if not apps:
        raise HTTPException(status_code=422, detail="Add at least one application")
    if len(apps) > 80:
        raise HTTPException(status_code=422, detail="Too many applications at once (limit 80)")
    try:
        wanted = [(uuid.UUID(str(a["student_id"])), uuid.UUID(str(a["job_id"]))) for a in apps]
    except (KeyError, ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Each application needs a student_id and a job_id") from None
    jobs_by_id = {j.id: j for j in (await db.execute(
        select(JobDescription).where(JobDescription.id.in_({j for _, j in wanted}), JobDescription.user_id == user_id)
    )).scalars().all()}
    if any(j not in jobs_by_id for _, j in wanted):
        raise HTTPException(status_code=404, detail="Job not found")
    mine = {uid for (uid,) in (await db.execute(
        select(User.id).where(User.id.in_({sid for sid, _ in wanted}), (User.managed_by == user_id) | (User.id == user_id))
    )).all()}
    if any(sid not in mine for sid, _ in wanted):
        raise HTTPException(status_code=404, detail="Student not found")
    strategy = payload.get("strategy") or c.strategy
    if strategy not in STRATEGIES:
        raise HTTPException(status_code=422, detail=f"strategy must be one of {STRATEGIES}")
    c.strategy = strategy

    # "Heavy" = a job whose text is longer than the median: more requirements to analyse and match.
    sizes = sorted(len(jobs_by_id[j].raw_text or "") for _, j in wanted)
    median = sizes[len(sizes) // 2]
    pairs = [(sid, jobs_by_id[jid]) for sid, jid in wanted]

    batch_id = uuid.uuid4().hex[:8]
    jsvc = JobService(db)
    items: list[tuple[uuid.UUID, str]] = []
    for sid, job in pairs:
        job_for_student = job.id
        if job.user_id != sid:  # applying creates the student's own copy of the posting
            copy = await jsvc.create_job(JobCreate(title=job.title, company=job.company, location=job.location,
                                                   raw_text=(job.raw_text or "")[: get_settings().JD_MAX_CHARS]), sid)
            job_for_student = copy.id
        run = AgentRun(user_id=sid, status="queued", input_data={
            "job_id": str(job_for_student), "user_id": str(sid), "auto_finish": True,
            "target_score_pct": int(payload.get("target_score_pct", 70)),
        })
        db.add(run)
        await db.flush()
        items.append((run.id, "heavy" if len(set(sizes)) > 1 and len(job.raw_text or "") > median else "light"))
    await db.commit()
    await c.enqueue(db, items, batch_id, strategy)
    n_heavy = sum(1 for _, k in items if k == "heavy")
    count = len(items)
    return {"batch_id": batch_id, "count": count, "strategy": strategy, "heavy": n_heavy}


def _task_dict(t: ClusterTask) -> dict[str, Any]:
    def sec(a, b):
        return None if a is None or b is None else round((b - a).total_seconds(), 1)

    return {"run_id": str(t.run_id), "batch_id": t.batch_id, "strategy": t.strategy, "load": t.load_kind,
            "status": t.status, "worker": t.worker_id, "attempts": t.attempts, "note": t.note,
            "queued_at": t.queued_at.isoformat() if t.queued_at else None,
            "waited_s": sec(t.queued_at, t.started_at), "took_s": sec(t.started_at, t.finished_at),
            "total_s": sec(t.queued_at, t.finished_at)}


@router.get("/tasks")
async def tasks(
    batch_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[dict[str, Any]]:
    owned = _owned_runs(user_id)
    if batch_id is None:
        latest = (await db.execute(select(ClusterTask.batch_id).where(ClusterTask.run_id.in_(owned))
                                   .order_by(ClusterTask.queued_at.desc()).limit(1))).scalar()
        if latest is None:
            return []
        batch_id = latest
    rows = (await db.execute(select(ClusterTask).where(ClusterTask.batch_id == batch_id, ClusterTask.run_id.in_(owned))
                             .order_by(ClusterTask.queued_at))).scalars().all()
    runs = {r.id: r for r in (await db.execute(select(AgentRun).where(AgentRun.id.in_([t.run_id for t in rows])))).scalars()}
    job_ids = []
    for r in runs.values():
        try:
            job_ids.append(uuid.UUID(str((r.input_data or {}).get("job_id"))))
        except ValueError:
            pass
    titles = {j.id: j.title or "Untitled job" for j in (await db.execute(
        select(JobDescription).where(JobDescription.id.in_(job_ids)))).scalars()}
    names = {u.id: u.full_name for u in (await db.execute(
        select(User).where(User.id.in_([r.user_id for r in runs.values()])))).scalars()}
    out = []
    for t in rows:
        d = _task_dict(t)
        jid = (runs[t.run_id].input_data or {}).get("job_id") if t.run_id in runs else None
        try:
            d["job"] = titles.get(uuid.UUID(jid)) if jid else None
        except ValueError:
            d["job"] = None
        r = runs.get(t.run_id)
        d["student"] = names.get(r.user_id) if r else None
        sm = ((r.result_data or {}).get("summary") or {}) if r else {}
        d["before"], d["after"] = sm.get("before"), sm.get("after")
        d["result"] = None if not sm else ("met" if sm.get("met") else "below")
        out.append(d)
    return out


@router.delete("/history")
async def clear_history(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Forget the caller's finished batches (tasks still waiting or running are kept)."""
    res = await db.execute(delete(ClusterTask).where(
        ClusterTask.status.in_(("done", "failed")), ClusterTask.run_id.in_(_owned_runs(user_id))))
    await db.commit()
    return {"removed": res.rowcount}


@router.get("/tasks/{run_id}")
async def task_details(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, Any]:
    """Everything the system worked out for one application."""
    run = (await db.execute(select(AgentRun).where(AgentRun.id == run_id, AgentRun.id.in_(_owned_runs(user_id))))).scalars().first()
    if run is None:
        raise HTTPException(status_code=404, detail="Task not found")
    student = (await db.execute(select(User.full_name).where(User.id == run.user_id))).scalar()
    job_id = (run.input_data or {}).get("job_id")
    job = None
    try:
        job = (await db.execute(select(JobDescription).where(JobDescription.id == uuid.UUID(job_id)))).scalars().first()
    except (ValueError, TypeError):
        pass
    task = (await db.execute(select(ClusterTask).where(ClusterTask.run_id == run_id))).scalars().first()
    return {"student": student, "job": job.title if job else None, "company": job.company if job else None,
            "worker": task.worker_id if task else None, "attempts": task.attempts if task else 0,
            **((run.result_data or {}).get("summary") or {})}


@router.get("/batches")
async def batches(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[dict[str, Any]]:
    """Per-batch results: how the work was shared and how long the batch took."""
    rows = (await db.execute(select(ClusterTask).where(ClusterTask.run_id.in_(_owned_runs(user_id)))
                             .order_by(ClusterTask.queued_at))).scalars().all()
    groups: dict[str, list[ClusterTask]] = defaultdict(list)
    for t in rows:
        groups[t.batch_id].append(t)
    out = []
    for bid, ts in groups.items():
        done = [t for t in ts if t.status == "done" and t.finished_at]
        per_worker: dict[str, int] = defaultdict(int)
        for t in done:
            per_worker[t.worker_id or "?"] += 1
        total = None
        if done and len(done) == len(ts):
            total = round((max(t.finished_at for t in done) - min(t.queued_at for t in ts)).total_seconds(), 1)
        avg = round(sum((t.finished_at - t.queued_at).total_seconds() for t in done) / len(done), 1) if done else None
        out.append({"batch_id": bid, "strategy": ts[0].strategy, "tasks": len(ts), "done": len(done),
                    "total_seconds": total, "avg_seconds": avg,
                    "throughput_per_min": round(len(done) / total * 60, 1) if total else None,
                    "per_worker": dict(per_worker), "reassigned": sum(1 for t in ts if t.attempts > 0),
                    "heavy": sum(1 for t in ts if t.load_kind == "heavy")})
    return out[::-1]
