"""Endpoints for Job Description management, AI analysis, and semantic matching."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.schemas.job import (
    JobAnalysisResponse,
    JobCreate,
    JobMatchRequest,
    JobMatchResponse,
    JobRequirementResponse,
    JobResponse,
    JobUpdate,
)
from app.services.extractor import get_extractor
from app.services.job_service import JobService
from app.workers.tasks.job_tasks import analyze_job_task, match_job_task

router = APIRouter()


def get_job_service(db: AsyncSession = Depends(get_db)) -> JobService:
    return JobService(db)


# ---------------- Job file upload ----------------
MAX_JOB_FILE_BYTES = 10 * 1024 * 1024


def _guess_job_fields(job_text: str) -> dict[str, str]:
    """Guess title, company, location and type from the first lines of a job description.

    Most postings start with the role on line one and "Company | Location | Type" on line two.
    Anything we can't read is left blank for the user to fill in.
    """
    non_empty_lines = [line.strip() for line in job_text.splitlines() if line.strip()]
    guessed = {"title": "", "company": "", "location": "", "employment_type": ""}
    if not non_empty_lines:
        return guessed
    guessed["title"] = non_empty_lines[0][:200]
    if len(non_empty_lines) > 1 and "|" in non_empty_lines[1]:
        header_parts = [part.strip() for part in non_empty_lines[1].split("|") if part.strip()]
        for field_name, part in zip(("company", "location", "employment_type"), header_parts):
            guessed[field_name] = part[:200]
    return guessed


@router.post("/extract")
async def extract_job_file(
    file: UploadFile = File(...),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> dict[str, str]:
    """Read a job description from a PDF or DOCX file and return its text plus guessed fields.

    Nothing is saved here: the form is filled in so the user can check it before creating the job.
    """
    filename = file.filename or "job_description.pdf"
    lower_name = filename.lower()
    if not (lower_name.endswith(".pdf") or lower_name.endswith(".docx")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .pdf and .docx files are supported.")
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    if len(file_bytes) > MAX_JOB_FILE_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File size exceeds 10MB limit.")
    try:
        job_text = get_extractor(filename).extract(file_bytes).strip()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not job_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No text found in the file (is it a scanned image?).")
    return {**_guess_job_fields(job_text), "raw_text": job_text}


# ---------------- Job CRUD ----------------
@router.get("", response_model=list[JobResponse])
async def list_jobs(
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[JobResponse]:
    """List all candidate job descriptions."""
    return await service.list_jobs(user_id)  # type: ignore[return-value]


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobCreate,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobResponse:
    """Create a new Job Description."""
    return await service.create_job(payload, user_id)  # type: ignore[return-value]


@router.get("/{id}", response_model=JobResponse)
async def get_job(
    id: uuid.UUID,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobResponse:
    """Get Job Description details, requirements, and analysis."""
    job = await service.get_job(id, user_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job description not found")
    return job  # type: ignore[return-value]


@router.put("/{id}", response_model=JobResponse)
async def update_job(
    id: uuid.UUID,
    payload: JobUpdate,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobResponse:
    """Update job description fields."""
    job = await service.update_job(id, payload, user_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job description not found")
    return job  # type: ignore[return-value]


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_job(
    id: uuid.UUID,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> None:
    """Delete job description and all associated requirements and matches."""
    deleted = await service.delete_job(id, user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job description not found")


# ---------------- Job Analysis ----------------
@router.post("/{id}/analyze", response_model=JobAnalysisResponse)
async def analyze_job(
    id: uuid.UUID,
    async_mode: bool = Query(False, description="Dispatch as background Celery task"),
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobAnalysisResponse:
    """Trigger job description parsing and requirement extraction."""
    job = await service.get_job(id, user_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job description not found")

    if async_mode:
        task = analyze_job_task.delay(str(id), str(user_id))
        # Return pending analysis object with task info
        return JobAnalysisResponse(
            id=uuid.uuid4(),
            job_id=id,
            status="QUEUED",
            summary=f"Analysis task dispatched: {task.id}",
            total_requirements=0,
            total_skills=0,
            raw_analysis_json={"task_id": task.id},
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    # Synchronous execution
    analysis = await service.analyze_job(id, user_id)
    if not analysis:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Failed to analyze job description")
    return analysis  # type: ignore[return-value]


@router.get("/{id}/analysis", response_model=JobAnalysisResponse)
async def get_job_analysis(
    id: uuid.UUID,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobAnalysisResponse:
    """Retrieve structured analysis for a job description."""
    analysis = await service.get_analysis(id, user_id)
    if not analysis:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No analysis found for this job")
    return analysis  # type: ignore[return-value]


@router.get("/{id}/requirements", response_model=list[JobRequirementResponse])
async def list_job_requirements(
    id: uuid.UUID,
    category: str | None = Query(None, description="Filter by category (SKILL, EXPERIENCE, etc.)"),
    importance: str | None = Query(None, description="Filter by importance (REQUIRED, PREFERRED)"),
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[JobRequirementResponse]:
    """List extracted requirements for a job description."""
    requirements = await service.get_requirements(
        job_id=id,
        user_id=user_id,
        category=category,
        importance=importance,
    )
    return requirements  # type: ignore[return-value]


# ---------------- Matching ----------------
@router.post("/{id}/match", response_model=JobMatchResponse)
async def match_job(
    id: uuid.UUID,
    payload: JobMatchRequest,
    async_mode: bool = Query(False, description="Dispatch as background Celery task"),
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobMatchResponse:
    """Run semantic matching against candidate Master Profile or a specific Resume Version."""
    job = await service.get_job(id, user_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job description not found")

    if async_mode:
        task = match_job_task.delay(str(id), payload.model_dump(), str(user_id))
        return JobMatchResponse(
            id=uuid.uuid4(),
            job_id=id,
            user_id=user_id,
            profile_id=uuid.uuid4(),
            target_type=payload.target_type,
            overall_score=0.0,
            breakdown_scores={},
            score_weights={},
            status="QUEUED",
            error_detail=f"Match task dispatched: {task.id}",
            created_at=job.created_at,
            updated_at=job.updated_at,
            items=[],
        )

    # Synchronous execution
    match = await service.match_job(id, payload, user_id)
    if not match:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Failed to compute match")
    return match  # type: ignore[return-value]


@router.get("/{id}/matches", response_model=list[JobMatchResponse])
async def list_job_matches(
    id: uuid.UUID,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[JobMatchResponse]:
    """List match history for a job description."""
    matches = await service.list_matches(id, user_id)
    return matches  # type: ignore[return-value]


@router.get("/{id}/matches/{match_id}", response_model=JobMatchResponse)
async def get_job_match(
    id: uuid.UUID,
    match_id: uuid.UUID,
    service: JobService = Depends(get_job_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> JobMatchResponse:
    """Get detailed match results, component scores, and requirement evidence breakdown."""
    match = await service.get_match(id, match_id, user_id)
    if not match:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match record not found")
    return match  # type: ignore[return-value]

