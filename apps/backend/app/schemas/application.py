"""Pydantic schemas for Job Applications tracking."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator


class EmptyStringToNoneModel(BaseModel):
    """Base model that automatically coerces empty strings to None for optional fields."""

    @model_validator(mode="before")
    @classmethod
    def empty_strings_to_none(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {
                k: (None if isinstance(v, str) and v.strip() == "" else v)
                for k, v in data.items()
            }
        return data


class ApplicationBase(EmptyStringToNoneModel):
    company: str
    position: str
    status: str = "APPLIED"
    location: str | None = None
    salary_range: str | None = None
    job_url: str | None = None
    applied_date: date | None = None
    notes: str | None = None
    job_id: uuid.UUID | None = None
    resume_id: uuid.UUID | None = None
    resume_version_id: uuid.UUID | None = None


class ApplicationCreate(ApplicationBase):
    pass


class ApplicationUpdate(EmptyStringToNoneModel):
    company: str | None = None
    position: str | None = None
    status: str | None = None
    location: str | None = None
    salary_range: str | None = None
    job_url: str | None = None
    applied_date: date | None = None
    notes: str | None = None
    job_id: uuid.UUID | None = None
    resume_id: uuid.UUID | None = None
    resume_version_id: uuid.UUID | None = None


class ApplicationResponse(ApplicationBase):
    id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ApplicationStatsResponse(BaseModel):
    total: int
    applied: int
    screening: int
    interviewing: int
    offered: int
    rejected: int
    withdrawn: int
