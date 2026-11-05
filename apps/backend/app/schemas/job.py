"""Pydantic schemas for Job Description, Requirements, Analysis, and Matching."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ---------------- Job Description Schemas ----------------
class JobBase(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    company: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=300)
    employment_type: str | None = Field(default=None, max_length=100)
    source_url: str | None = Field(default=None, max_length=1024)
    # Guardrail: a job description must have real text and cannot be huge.
    raw_text: str = Field(min_length=20, max_length=30000)


class JobCreate(JobBase):
    pass


class JobUpdate(BaseModel):
    title: str | None = None
    company: str | None = None
    location: str | None = None
    employment_type: str | None = None
    source_url: str | None = None
    raw_text: str | None = Field(default=None, min_length=20, max_length=30000)
    status: str | None = None


# ---------------- Requirement Schemas ----------------
class JobRequirementResponse(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    text: str
    category: str
    importance: str
    extracted_skill: str | None = None
    min_experience_years: float | None = None
    confidence: float
    source_section: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class JobSkillRequirementResponse(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    requirement_id: uuid.UUID | None = None
    skill_name: str
    normalized_skill: str
    category: str | None = None
    importance: str
    min_years: float | None = None
    confidence: float
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Analysis Schemas ----------------
class JobAnalysisResponse(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    status: str
    summary: str | None = None
    total_requirements: int = 0
    total_skills: int = 0
    raw_analysis_json: Any | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Match Schemas ----------------
class JobMatchItemResponse(BaseModel):
    id: uuid.UUID
    job_match_id: uuid.UUID
    requirement_id: uuid.UUID
    status: str  # MATCHED, PARTIAL, MISSING, UNKNOWN
    score: float
    matched_entity_type: str | None = None
    matched_entity_id: str | None = None
    matched_entity_name: str | None = None
    evidence_summary: str | None = None
    evidence_source: str | None = None
    explanation: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class JobMatchWeightsSchema(BaseModel):
    required_skills: float = 0.35
    preferred_skills: float = 0.15
    experience_relevance: float = 0.20
    project_relevance: float = 0.15
    semantic_alignment: float = 0.15


class JobMatchRequest(BaseModel):
    target_type: str = "PROFILE"  # "PROFILE" or "RESUME_VERSION"
    resume_version_id: uuid.UUID | None = None
    weights: JobMatchWeightsSchema | None = None


class JobMatchResponse(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    user_id: uuid.UUID
    profile_id: uuid.UUID
    resume_version_id: uuid.UUID | None = None
    target_type: str
    overall_score: float
    breakdown_scores: dict[str, float]
    score_weights: dict[str, float]
    status: str
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime
    items: list[JobMatchItemResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


# ---------------- Full Job Response ----------------
class JobResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    title: str | None = None
    company: str | None = None
    location: str | None = None
    employment_type: str | None = None
    source_url: str | None = None
    raw_text: str
    normalized_text: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime
    analysis: JobAnalysisResponse | None = None
    requirements: list[JobRequirementResponse] = Field(default_factory=list)
    skills: list[JobSkillRequirementResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)

