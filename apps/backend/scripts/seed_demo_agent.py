"""Idempotent demo seed script for ResumeForge.

Creates:
  - Default user (00000000-0000-0000-0000-000000000001) and its Profile if missing.
  - Profile data: skills (Python, FastAPI, PostgreSQL, Docker, Redis, React) and
    two experience entries — deliberately WITHOUT Kubernetes.
  - One Resume with two versions (v1 weaker, v2 stronger).
  - Two JobDescriptions:
      jd_good  — Python/FastAPI backend role the profile matches well.
      jd_hard  — DevOps/Platform role requiring Kubernetes + Terraform that the
                 profile cannot satisfy.

Run inside the backend container:
  docker compose exec backend python scripts/seed_demo_agent.py

All operations are idempotent: re-running is safe.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

# Allow running from any directory (adds /app to path when inside container)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.models.experience import Experience
from app.models.job_description import JobDescription
from app.models.profile import Profile
from app.models.project import Project
from app.models.resume import Resume
from app.models.resume_version import ResumeVersion
from app.models.skill import Skill
from app.models.user import User

DEFAULT_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _get_or_create_user(db: AsyncSession) -> User:
    result = await db.execute(select(User).where(User.id == DEFAULT_USER_ID))
    user = result.scalar_one_or_none()
    if not user:
        user = User(
            id=DEFAULT_USER_ID,
            email="candidate@resumeforge.local",
            full_name="Candidate User",
            role="CANDIDATE",
            is_active=True,
            onboarding_completed=True,
        )
        db.add(user)
        await db.flush()
        print(f"  [created] user {DEFAULT_USER_ID}")
    else:
        print(f"  [exists]  user {DEFAULT_USER_ID}")
    return user


async def _get_or_create_profile(db: AsyncSession, user: User) -> Profile:
    result = await db.execute(
        select(Profile).where(Profile.user_id == user.id)
    )
    profile = result.scalar_one_or_none()
    if not profile:
        profile = Profile(
            user_id=user.id,
            full_name="Candidate User",
            email="candidate@resumeforge.local",
            headline="Senior Backend Engineer",
            summary=(
                "Experienced backend engineer with 6+ years building scalable APIs "
                "using Python and FastAPI. Strong in PostgreSQL, Docker, and Redis. "
                "No Kubernetes or Terraform experience."
            ),
            years_of_experience=6.0,
            location="Remote",
            preferred_roles=["Backend Engineer", "Software Engineer"],
        )
        db.add(profile)
        await db.flush()
        print(f"  [created] profile {profile.id}")
    else:
        print(f"  [exists]  profile {profile.id}")
    return profile


SKILLS = [
    ("Python", "programming_language", "expert", 6.0),
    ("FastAPI", "framework", "expert", 4.0),
    ("PostgreSQL", "database", "advanced", 5.0),
    ("Docker", "devops", "advanced", 4.0),
    ("Redis", "database", "intermediate", 3.0),
    ("React", "frontend", "intermediate", 2.0),
    ("SQLAlchemy", "orm", "advanced", 4.0),
    ("REST APIs", "architecture", "expert", 6.0),
]


async def _ensure_skills(db: AsyncSession, profile: Profile) -> None:
    result = await db.execute(
        select(Skill.name).where(Skill.profile_id == profile.id)
    )
    existing = {row[0] for row in result.all()}
    added = 0
    for name, category, proficiency, years in SKILLS:
        if name not in existing:
            db.add(
                Skill(
                    profile_id=profile.id,
                    name=name,
                    normalized_name=name.lower(),
                    category=category,
                    proficiency=proficiency,
                    years_of_experience=years,
                    source="USER_PROVIDED",
                    confidence=1.0,
                )
            )
            added += 1
    if added:
        await db.flush()
    print(f"  [skills]  {added} added, {len(existing)} already existed")


EXPERIENCES = [
    {
        "company": "TechCorp Inc.",
        "title": "Senior Backend Engineer",
        "employment_type": "Full-time",
        "start_date": "2021-03",
        "end_date": None,
        "is_current": True,
        "description": (
            "Led development of high-throughput REST APIs using FastAPI and PostgreSQL. "
            "Containerised all services with Docker. Reduced P99 latency by 40% through "
            "query optimisation and Redis caching."
        ),
        "achievements": [
            "Reduced API latency by 40%",
            "Designed multi-tenant data model serving 500k users",
            "Mentored 3 junior engineers",
        ],
    },
    {
        "company": "Startup Labs",
        "title": "Backend Engineer",
        "employment_type": "Full-time",
        "start_date": "2018-06",
        "end_date": "2021-02",
        "is_current": False,
        "description": (
            "Built Python microservices and RESTful APIs. Maintained PostgreSQL schemas "
            "and wrote complex SQL for analytics. Integrated Redis for session management."
        ),
        "achievements": [
            "Delivered 8 microservices on schedule",
            "Reduced DB query count by 30% via batch loading",
        ],
    },
]


async def _ensure_experiences(db: AsyncSession, profile: Profile) -> None:
    result = await db.execute(select(Experience).where(Experience.profile_id == profile.id))
    existing = list(result.scalars().all())
    existing_companies = {e.company for e in existing}
    # Backfill rows seeded by an earlier version of this script: the profile API
    # requires source and confidence, so rows without them made GET /profile fail.
    fixed = 0
    for e in existing:
        if e.source is None or e.confidence is None:
            e.source = e.source or "USER_PROVIDED"
            e.confidence = 1.0 if e.confidence is None else e.confidence
            fixed += 1
    added = 0
    for exp in EXPERIENCES:
        if exp["company"] not in existing_companies:
            db.add(Experience(profile_id=profile.id, source="USER_PROVIDED", confidence=1.0, **exp))
            added += 1
    if added or fixed:
        await db.flush()
    print(f"  [exp]     {added} added, {len(existing_companies)} already existed, {fixed} repaired")


async def _ensure_projects(db: AsyncSession, profile: Profile) -> None:
    result = await db.execute(select(Project.name).where(Project.profile_id == profile.id))
    existing = {row[0] for row in result.all()}
    name = "Job Board API"
    if name not in existing:
        db.add(
            Project(
                profile_id=profile.id,
                name=name,
                technologies=["Python", "FastAPI", "PostgreSQL", "Docker", "Redis"],
                description=(
                    "REST API for a job board built with Python and FastAPI on PostgreSQL, "
                    "containerised with Docker and cached with Redis."
                ),
            )
        )
        await db.flush()
    print(f"  [project] {'added' if name not in existing else 'already existed'}")


RESUME_TITLE = "Demo Resume — Backend Engineer"

V1_TEXT = """
Jane Candidate
Backend Developer

SKILLS: Python, PostgreSQL, Docker

EXPERIENCE:
Startup Labs (2018–2021): Wrote Python services and SQL queries.

EDUCATION:
B.Sc. Computer Science, State University, 2018
""".strip()

V2_TEXT = """
Jane Candidate | candidate@resumeforge.local | Remote
Senior Backend Engineer

SUMMARY:
6+ years building production-grade Python/FastAPI services. Expert in PostgreSQL
query optimisation, Redis caching, and Docker-based deployments. Delivered APIs
serving 500k+ users with <50ms P99 latency.

SKILLS: Python (expert), FastAPI (expert), PostgreSQL (advanced), Docker (advanced),
        Redis (intermediate), SQLAlchemy (advanced), REST APIs (expert), React (intermediate)

EXPERIENCE:
TechCorp Inc. — Senior Backend Engineer (Mar 2021 – Present, Remote)
• Led development of high-throughput REST APIs (FastAPI + PostgreSQL)
• Reduced P99 latency by 40% via query optimisation and Redis caching
• Containerised all services with Docker; zero-downtime deploys
• Mentored 3 junior engineers

Startup Labs — Backend Engineer (Jun 2018 – Feb 2021)
• Delivered 8 microservices using Python and REST conventions
• Reduced DB query count by 30% via batch loading patterns

EDUCATION:
B.Sc. Computer Science, State University, 2018
""".strip()


async def _ensure_resume(
    db: AsyncSession, user: User
) -> tuple[ResumeVersion, ResumeVersion]:
    """Return (v1_weak, v2_strong), creating if missing."""
    result = await db.execute(
        select(Resume).where(Resume.user_id == user.id, Resume.title == RESUME_TITLE)
    )
    resume = result.scalar_one_or_none()
    if not resume:
        resume = Resume(
            user_id=user.id,
            title=RESUME_TITLE,
            target_role="Backend Engineer",
            status="DRAFT",
        )
        db.add(resume)
        await db.flush()
        print(f"  [created] resume {resume.id}")
    else:
        print(f"  [exists]  resume {resume.id}")

    # Fetch existing versions
    result = await db.execute(
        select(ResumeVersion)
        .where(ResumeVersion.resume_id == resume.id)
        .order_by(ResumeVersion.created_at)
    )
    versions = result.scalars().all()

    if len(versions) >= 2:
        v1, v2 = versions[0], versions[1]
        print(f"  [exists]  resume versions v1={v1.id} v2={v2.id}")
    else:
        existing_nums = {v.version_number for v in versions}

        v1: ResumeVersion | None = next(
            (v for v in versions if v.version_number == "v1"), None
        )
        if not v1:
            v1 = ResumeVersion(
                resume_id=resume.id,
                version_number="v1",
                extracted_text=V1_TEXT,
                change_summary="Initial weak version — minimal content.",
                status="UPLOADED",
                created_by=user.id,
            )
            db.add(v1)
            await db.flush()
            print(f"  [created] resume_version v1 {v1.id}")

        v2: ResumeVersion | None = next(
            (v for v in versions if v.version_number == "v2"), None
        )
        if not v2:
            v2 = ResumeVersion(
                resume_id=resume.id,
                version_number="v2",
                parent_version_id=v1.id,
                extracted_text=V2_TEXT,
                change_summary="Stronger version with full skills, metrics, and summary.",
                status="UPLOADED",
                created_by=user.id,
            )
            db.add(v2)
            await db.flush()
            print(f"  [created] resume_version v2 {v2.id}")

        # Set active version to stronger one
        resume.active_version_id = v2.id
        await db.flush()

    return v1, v2


JD_GOOD_TITLE = "Senior Backend Engineer — Python/FastAPI"
JD_GOOD_RAW = """
We're looking for a Senior Backend Engineer to join our platform team.

Requirements:
- 5+ years of Python development
- Proficient in FastAPI or equivalent async frameworks
- Strong PostgreSQL skills (query optimisation, indexing)
- Experience with Docker-based deployments
- Redis or equivalent caching layer experience
- REST API design best practices

Nice to have:
- React or frontend exposure
- Experience with high-traffic systems (100k+ users)

We do NOT require Kubernetes or cloud orchestration experience.
""".strip()

JD_HARD_TITLE = "Platform / DevOps Engineer — Kubernetes & Terraform"
JD_HARD_RAW = """
We are seeking a Platform Engineer to own our cloud infrastructure.

Requirements:
- 4+ years in DevOps or Platform Engineering
- Expert-level Kubernetes (K8s) — cluster administration, Helm charts, RBAC
- Terraform for infrastructure-as-code (AWS or GCP)
- CI/CD pipeline ownership (GitHub Actions / ArgoCD)
- Python scripting for automation
- Strong understanding of container orchestration at scale

Nice to have:
- Istio service mesh
- Prometheus + Grafana observability stack
- Experience with multi-region deployments

This role is NOT a backend/API development role.
""".strip()


async def _ensure_job(
    db: AsyncSession, user: User, title: str, raw_text: str
) -> JobDescription:
    result = await db.execute(
        select(JobDescription).where(
            JobDescription.user_id == user.id,
            JobDescription.title == title,
        )
    )
    jd = result.scalar_one_or_none()
    if not jd:
        jd = JobDescription(
            user_id=user.id,
            title=title,
            raw_text=raw_text,
            status="DRAFT",
        )
        db.add(jd)
        await db.flush()
        print(f"  [created] job_description '{title}' {jd.id}")
    else:
        print(f"  [exists]  job_description '{title}' {jd.id}")
    return jd


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def seed() -> None:
    print("\n=== seed_demo_agent.py ===\n")

    async with AsyncSessionLocal() as db:
        async with db.begin():
            user = await _get_or_create_user(db)
            profile = await _get_or_create_profile(db, user)
            await _ensure_skills(db, profile)
            await _ensure_experiences(db, profile)
            await _ensure_projects(db, profile)
            v1, v2 = await _ensure_resume(db, user)
            jd_good = await _ensure_job(db, user, JD_GOOD_TITLE, JD_GOOD_RAW)
            jd_hard = await _ensure_job(db, user, JD_HARD_TITLE, JD_HARD_RAW)

    print("\n=== Done ===")
    print(f"  user_id          : {DEFAULT_USER_ID}")
    print(f"  resume_version_v1: {v1.id}  (weaker baseline)")
    print(f"  resume_version_v2: {v2.id}  (stronger, active)")
    print(f"  job_id_good      : {jd_good.id}  ({JD_GOOD_TITLE})")
    print(f"  job_id_hard      : {jd_hard.id}  ({JD_HARD_TITLE})")
    print()


if __name__ == "__main__":
    asyncio.run(seed())

