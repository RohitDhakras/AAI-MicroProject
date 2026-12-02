"""Pydantic schemas for Resume and ResumeVersion entities."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ---------------- Resume Version Schemas ----------------
class ResumeVersionBase(BaseModel):
    version_number: str = "v1.0"
    target_job_id: uuid.UUID | None = None
    change_summary: str | None = None


class ResumeVersionCreate(ResumeVersionBase):
    parent_version_id: uuid.UUID | None = None
    extracted_text: str | None = None
    structured_snapshot: Any | None = None


class ResumeVersionClone(BaseModel):
    version_number: str
    change_summary: str | None = None


class ResumeVersionResponse(BaseModel):
    id: uuid.UUID
    resume_id: uuid.UUID
    version_number: str
    parent_version_id: uuid.UUID | None = None
    target_job_id: uuid.UUID | None = None
    file_path: str | None = None
    extracted_text: str | None = None
    structured_snapshot: Any | None = None
    change_summary: str | None = None
    status: str
    error_detail: str | None = None
    created_at: datetime
    created_by: uuid.UUID | None = None

    model_config = ConfigDict(from_attributes=True)


# ---------------- Resume Master Schemas ----------------
class ResumeBase(BaseModel):
    title: str
    description: str | None = None
    target_role: str | None = None
    target_company: str | None = None


class ResumeCreate(ResumeBase):
    initial_version_number: str = "v1.0"


class ResumeUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    target_role: str | None = None
    target_company: str | None = None
    active_version_id: uuid.UUID | None = None
    status: str | None = None


class ResumeResponse(ResumeBase):
    id: uuid.UUID
    user_id: uuid.UUID
    active_version_id: uuid.UUID | None = None
    status: str
    created_at: datetime
    updated_at: datetime
    versions: list[ResumeVersionResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)



class VersionReviewRequest(BaseModel):
    """Two versions of one resume to compare, and optionally a job to compare them for."""

    base_version_id: uuid.UUID
    compare_version_id: uuid.UUID
    job_id: uuid.UUID | None = None
