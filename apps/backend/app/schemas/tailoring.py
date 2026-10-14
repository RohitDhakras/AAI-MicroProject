"""Pydantic schemas for Tailoring, Truth Guard, and Version Diffing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SuggestionEvidenceResponse(BaseModel):
    id: uuid.UUID
    suggestion_id: uuid.UUID
    evidence_type: str
    evidence_id: uuid.UUID | None = None
    source: str
    supporting_text: str | None = None
    confidence: float
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ResumeSuggestionResponse(BaseModel):
    id: uuid.UUID
    tailoring_job_id: uuid.UUID
    resume_version_id: uuid.UUID
    section: str
    suggestion_type: str
    original_content: str | None = None
    proposed_content: str
    reason: str
    confidence: float
    status: str
    truth_guard_status: str
    truth_guard_reason: str | None = None
    claim_breakdown_json: Any | None = None
    user_notes: str | None = None
    created_at: datetime
    updated_at: datetime
    evidence_items: list[SuggestionEvidenceResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class ResumeTailoringJobResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    resume_version_id: uuid.UUID
    job_description_id: uuid.UUID
    status: str
    prompt_version: str
    model_metadata: dict[str, Any] | None = None
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime
    suggestions: list[ResumeSuggestionResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class TailorTriggerRequest(BaseModel):
    job_description_id: uuid.UUID
    prompt_override: str | None = None


class SuggestionUpdateRequest(BaseModel):
    status: str = Field(..., description="ACCEPTED, REJECTED, MODIFIED")
    proposed_content: str | None = None
    user_notes: str | None = None


class ApplySuggestionsRequest(BaseModel):
    suggestion_ids: list[uuid.UUID]
    change_summary: str | None = None
    trigger_match: bool = True


class LineDiffItem(BaseModel):
    type: str  # ADD, REMOVE, UNCHANGED
    content: str


class VersionDiffResponse(BaseModel):
    original_version_id: uuid.UUID
    compared_version_id: uuid.UUID
    similarity_ratio: float
    added_lines: int
    removed_lines: int
    unified_diff: str
    line_diffs: list[LineDiffItem]
    section_diffs: dict[str, Any] | None = None


class TailoringApplyResponse(BaseModel):
    new_version_id: uuid.UUID
    version_number: str
    parent_version_id: uuid.UUID
    accepted_count: int
    diff: VersionDiffResponse
    before_match: dict[str, Any] | None = None
    after_match: dict[str, Any] | None = None
    score_delta: float | None = None
    score_improved: bool = True
