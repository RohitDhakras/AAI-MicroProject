"""Pydantic schemas for Master Career Profile and its sub-entities."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EmptyStringToNoneModel(BaseModel):
    """Base model that automatically coerces empty or whitespace-only strings to None.

    This prevents 422 Unprocessable Content validation errors when HTML forms
    send empty string inputs for optional date, numeric, or string fields.
    """

    @model_validator(mode="before")
    @classmethod
    def empty_strings_to_none(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {
                k: None if (isinstance(v, str) and v.strip() == "") else v
                for k, v in data.items()
            }
        return data


# ---------------- Education Schemas ----------------
class EducationBase(EmptyStringToNoneModel):
    institution: str
    degree: str = "Degree"
    field_of_study: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    gpa: float | None = None
    percentage: float | None = None
    description: str | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_degree(cls, data: Any) -> Any:
        if isinstance(data, dict):
            deg = data.get("degree")
            if deg is None or (isinstance(deg, str) and not deg.strip()):
                data["degree"] = "Degree"
        return data


class EducationCreate(EducationBase):
    pass


class EducationUpdate(EmptyStringToNoneModel):
    institution: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    gpa: float | None = None
    percentage: float | None = None
    description: str | None = None


class EducationResponse(EducationBase):
    id: uuid.UUID
    profile_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Experience Schemas ----------------
class ExperienceBase(EmptyStringToNoneModel):
    company: str
    title: str
    employment_type: str | None = None
    location: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False
    description: str | None = None
    achievements: list[str] | None = Field(default_factory=list)


class ExperienceCreate(ExperienceBase):
    source: str = "USER_PROVIDED"
    confidence: float = 1.0


class ExperienceUpdate(EmptyStringToNoneModel):
    company: str | None = None
    title: str | None = None
    employment_type: str | None = None
    location: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool | None = None
    description: str | None = None
    achievements: list[str] | None = None


class ExperienceResponse(ExperienceBase):
    id: uuid.UUID
    profile_id: uuid.UUID
    source: str
    confidence: float
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Skill Schemas ----------------
class SkillBase(EmptyStringToNoneModel):
    name: str
    normalized_name: str | None = None
    category: str | None = "TECHNICAL"
    proficiency: str | None = None
    years_of_experience: float | None = None


class SkillCreate(SkillBase):
    source: str = "USER_PROVIDED"
    confidence: float = 1.0


class SkillUpdate(EmptyStringToNoneModel):
    name: str | None = None
    normalized_name: str | None = None
    category: str | None = None
    proficiency: str | None = None
    years_of_experience: float | None = None
    source: str | None = None
    confidence: float | None = None


class SkillResponse(SkillBase):
    id: uuid.UUID
    profile_id: uuid.UUID
    source: str
    confidence: float
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Project Schemas ----------------
class ProjectBase(EmptyStringToNoneModel):
    name: str
    description: str | None = None
    technologies: list[str] | None = Field(default_factory=list)
    role: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    project_url: str | None = None
    github_url: str | None = None
    achievements: list[str] | None = Field(default_factory=list)
    metrics: list[str] | None = Field(default_factory=list)


class ProjectCreate(ProjectBase):
    pass


class ProjectUpdate(EmptyStringToNoneModel):
    name: str | None = None
    description: str | None = None
    technologies: list[str] | None = None
    role: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    project_url: str | None = None
    github_url: str | None = None
    achievements: list[str] | None = None
    metrics: list[str] | None = None


class ProjectResponse(ProjectBase):
    id: uuid.UUID
    profile_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Certification Schemas ----------------
class CertificationBase(EmptyStringToNoneModel):
    name: str
    issuing_organization: str | None = None
    issue_date: str | None = None
    expiry_date: str | None = None
    credential_id: str | None = None
    credential_url: str | None = None


class CertificationCreate(CertificationBase):
    pass


class CertificationUpdate(EmptyStringToNoneModel):
    name: str | None = None
    issuing_organization: str | None = None
    issue_date: str | None = None
    expiry_date: str | None = None
    credential_id: str | None = None
    credential_url: str | None = None


class CertificationResponse(CertificationBase):
    id: uuid.UUID
    profile_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- Profile Master Schemas ----------------
class ProfileBase(EmptyStringToNoneModel):
    full_name: str
    headline: str | None = None
    summary: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None
    preferred_roles: list[str] | None = Field(default_factory=list)
    preferred_industries: list[str] | None = Field(default_factory=list)
    preferred_locations: list[str] | None = Field(default_factory=list)
    years_of_experience: float | None = None
    current_status: str | None = None


class ProfileUpdate(EmptyStringToNoneModel):
    full_name: str | None = None
    headline: str | None = None
    summary: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None
    preferred_roles: list[str] | None = None
    preferred_industries: list[str] | None = None
    preferred_locations: list[str] | None = None
    years_of_experience: float | None = None
    current_status: str | None = None


class ProfileResponse(ProfileBase):
    id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    educations: list[EducationResponse] = Field(default_factory=list)
    experiences: list[ExperienceResponse] = Field(default_factory=list)
    skills: list[SkillResponse] = Field(default_factory=list)
    projects: list[ProjectResponse] = Field(default_factory=list)
    certifications: list[CertificationResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class ProfileCompletenessResponse(BaseModel):
    overall: int
    sections: dict[str, int]
