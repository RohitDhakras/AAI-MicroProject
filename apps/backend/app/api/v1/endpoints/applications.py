"""Endpoints for Job Applications tracking."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.schemas.application import (
    ApplicationCreate,
    ApplicationResponse,
    ApplicationStatsResponse,
    ApplicationUpdate,
)
from app.services.application_service import ApplicationService

router = APIRouter()


def get_application_service(db: AsyncSession = Depends(get_db)) -> ApplicationService:
    return ApplicationService(db)


@router.get("", response_model=list[ApplicationResponse])
async def list_applications(
    status: str | None = Query(None, description="Filter by status (APPLIED, INTERVIEWING, OFFERED, REJECTED)"),
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> list[ApplicationResponse]:
    """List candidate job applications."""
    return await service.list_applications(user_id, status=status)  # type: ignore[return-value]


@router.get("/stats", response_model=ApplicationStatsResponse)
async def get_application_stats(
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> ApplicationStatsResponse:
    """Get aggregate funnel statistics of applications."""
    return await service.get_stats(user_id)


@router.post("", response_model=ApplicationResponse, status_code=status.HTTP_201_CREATED)
async def create_application(
    payload: ApplicationCreate,
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> ApplicationResponse:
    """Log a new job application."""
    return await service.create_application(payload, user_id)  # type: ignore[return-value]


@router.get("/{id}", response_model=ApplicationResponse)
async def get_application(
    id: uuid.UUID,
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> ApplicationResponse:
    """Get details of a single application."""
    app = await service.get_application(id, user_id)
    if not app:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    return app  # type: ignore[return-value]


@router.put("/{id}", response_model=ApplicationResponse)
@router.patch("/{id}", response_model=ApplicationResponse)
async def update_application(
    id: uuid.UUID,
    payload: ApplicationUpdate,
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> ApplicationResponse:
    """Update fields or stage of an application."""
    app = await service.update_application(id, payload, user_id)
    if not app:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    return app  # type: ignore[return-value]


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_application(
    id: uuid.UUID,
    service: ApplicationService = Depends(get_application_service),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> None:
    """Delete an application."""
    deleted = await service.delete_application(id, user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
