"""Agent tools: thin wrappers over ResumeForge's real services.

Every tool receives the RunContext.  ``ctx.db`` is the live async session and
``ctx.artifacts`` is the run's working memory (JSON-safe values only, because
the Orchestrator persists it so a paused run can resume without redoing work).

Tools never decide anything.  They do one job, return plain data, and let the
Verifier / Diagnoser / DecisionMaker interpret it.

Tool                       Real service it calls
-------------------------  ---------------------------------------------------
parse_jd                   JobService.get_job / analyze_job (JD analyzer)
score_candidate_versions   JobService.match_job (matching engine) per version
select_base_version        picks from the scores above (pure logic)
tailor_resume              resume_tailoring_service + Truth Guard
apply_suggestions          tailoring endpoint logic -> new immutable version
verify_match               JobService.match_job on the version that was built
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.job_description import JobDescription
from app.models.job_match import JobMatchItem
from app.models.job_requirement import JobRequirement
from app.models.experience import Experience
from app.models.profile import Profile
from app.models.project import Project
from app.models.resume import Resume
from app.models.resume_version import ResumeVersion
from app.models.skill import Skill
from app.schemas.job import JobMatchRequest
from app.schemas.tailoring import ApplySuggestionsRequest
from app.services.guardrails import screen_untrusted_text
from app.services.agent.resume_reader import read_resume
from app.services.job_service import JobService
from app.services.tailoring import resume_tailoring_service
from app.services.truth_guard import truth_guard_service

# A JD parse that yields fewer requirements than this is treated as untrustworthy.
MIN_REQUIREMENTS = 3

# Truth Guard verdicts: what may be applied automatically, and what is blocked.
APPLICABLE_STATUSES = {"VERIFIED", "PARTIALLY_SUPPORTED"}
BLOCKING_STATUSES = {"UNSUPPORTED"}

# Used only by the fault-injection mode "unsupported_claim".  It is a made-up
# claim; the REAL Truth Guard is asked to judge it, nothing is hard-wired.
INJECTED_CLAIM = (
    "Led a team of 12 engineers to migrate production infrastructure to "
    "Kubernetes and Terraform, cutting cloud costs by 43%."
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _job_uuid(ctx: Any) -> uuid.UUID:
    try:
        return uuid.UUID(str(ctx.job_id))
    except ValueError as exc:
        raise ValueError(f"Invalid job_id: {ctx.job_id!r}") from exc


def _working_version_id(ctx: Any) -> str:
    """The resume version the agent is currently improving."""
    vid = ctx.artifacts.get("current_version_id") or ctx.artifacts.get("base_version_id")
    if not vid:
        raise ValueError("No base resume version selected yet")
    return str(vid)


async def _load_job_full(ctx: Any) -> JobDescription:
    stmt = (
        select(JobDescription)
        .options(
            selectinload(JobDescription.requirements),
            selectinload(JobDescription.skills),
            selectinload(JobDescription.analysis),
        )
        .where(JobDescription.id == _job_uuid(ctx))
    )
    job = (await ctx.db.execute(stmt)).scalars().first()
    if job is None:
        raise ValueError(f"Job {ctx.job_id} not found")
    return job


def _uid(ctx: Any) -> uuid.UUID:
    """The person (student) this run works for."""
    return uuid.UUID(str(ctx.user_id))


async def _load_profile_full(ctx: Any) -> Profile:
    stmt = (
        select(Profile)
        .options(
            selectinload(Profile.skills),
            selectinload(Profile.experiences),
            selectinload(Profile.projects),
            selectinload(Profile.educations),
            selectinload(Profile.certifications),
        )
        .where(Profile.user_id == _uid(ctx))
        .execution_options(populate_existing=True)  # always see rows added by earlier steps
    )
    profile = (await ctx.db.execute(stmt)).scalars().first()
    if profile is None:  # a new student has no profile yet: create an empty one
        from app.services.profile_service import ProfileService

        await ProfileService(ctx.db).get_or_create_profile(_uid(ctx))
        profile = (await ctx.db.execute(stmt)).scalars().first()
    if profile is None:
        raise ValueError("Candidate profile not found")
    return profile


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


async def parse_jd(ctx: Any) -> dict[str, Any]:
    """Make sure the job description has been analysed; report how trustworthy it is."""
    svc = JobService(ctx.db)
    job_id = _job_uuid(ctx)
    # Several workers may start runs for the same job at once: take a row lock so the job is
    # analysed exactly once (the others wait, then find the finished analysis).
    await ctx.db.execute(select(JobDescription.id).where(JobDescription.id == job_id).with_for_update())
    job = await svc.get_job(job_id, _uid(ctx))
    if job is None:
        raise ValueError(f"Job {ctx.job_id} not found")

    if not job.requirements or job.analysis is None:
        await svc.analyze_job(job_id, _uid(ctx))
        job = await svc.get_job(job_id, _uid(ctx))
        if job is None:
            raise ValueError(f"Job {ctx.job_id} disappeared during analysis")

    analysis = job.analysis
    raw = (analysis.raw_analysis_json or {}) if analysis else {}
    n_req = len(job.requirements)
    n_skills = len(job.skills)
    analysis_ok = bool(analysis) and analysis.status == "COMPLETED"

    # "Silent fallback" = the analysis ran but produced too little to rely on.
    trustworthy = analysis_ok and n_req >= MIN_REQUIREMENTS
    ctx.artifacts["requirement_count"] = n_req
    return {
        "status": "parsed",
        "source": "structured" if trustworthy else "llm_fallback",
        "analysis_source": raw.get("source"),
        "analysis_status": analysis.status if analysis else None,
        "requirement_count": n_req,
        "skill_count": n_skills,
        # Guardrail report: instruction-like lines found in the job text (kept away from the model)
        "injection_lines_removed": len(screen_untrusted_text(job.raw_text or "")[1]),
    }


def _is_meaningful(req: Any) -> bool:
    """Skip posting lines that are not real requirements (headings, perks, boilerplate)."""
    if req.extracted_skill:
        return True
    return (req.category or "").upper() in ("SKILL", "RESPONSIBILITY", "EXPERIENCE", "EDUCATION")


async def _unmatched_requirements(ctx: Any, match_id: Any) -> list[str]:
    """Requirement labels a match left uncovered (required ones first)."""
    stmt = (
        select(JobMatchItem, JobRequirement)
        .join(JobRequirement, JobRequirement.id == JobMatchItem.requirement_id)
        .where(JobMatchItem.job_match_id == match_id)
    )
    required: list[str] = []
    optional: list[str] = []
    for item, req in (await ctx.db.execute(stmt)).all():
        if item.status in ("MATCHED", "PARTIAL"):
            continue
        if not _is_meaningful(req):
            continue
        label = (req.extracted_skill or req.text[:80]).strip().rstrip(".")
        (required if req.importance == "REQUIRED" else optional).append(label)
    return required + optional


async def score_candidate_versions(ctx: Any) -> dict[str, Any]:
    """Score every existing resume version of the user against the job."""
    stmt = (
        select(ResumeVersion.id, ResumeVersion.version_number, Resume.title)
        .join(Resume, Resume.id == ResumeVersion.resume_id)
        .where(Resume.user_id == _uid(ctx))
        .order_by(ResumeVersion.created_at)
    )
    rows = (await ctx.db.execute(stmt)).all()
    created_by_agent = set(ctx.artifacts.get("created_versions", []))

    svc = JobService(ctx.db)
    job_id = _job_uuid(ctx)
    scores: dict[str, float] = {}
    labels: dict[str, str] = {}
    gaps: dict[str, list[str]] = {}
    for vid, vnum, title in rows:
        if str(vid) in created_by_agent:
            continue  # only score the user's own versions, not the agent's output
        match = await svc.match_job(
            job_id,
            JobMatchRequest(target_type="RESUME_VERSION", resume_version_id=vid),
            _uid(ctx),
        )
        if match is not None:
            scores[str(vid)] = float(match.overall_score)
            labels[str(vid)] = f"{title} {vnum}"
            gaps[str(vid)] = await _unmatched_requirements(ctx, match.id)

    ctx.artifacts["version_scores"] = scores
    ctx.artifacts["version_labels"] = labels
    ctx.artifacts["version_gaps"] = gaps  # what each version is missing, for the escalation report
    return {"scores": scores, "labels": labels}


async def select_base_version(ctx: Any) -> dict[str, Any]:
    """Pick the base version: the user's pinned one first, otherwise the best score.

    Called again after a ``switch_base`` decision: versions already tried are
    skipped, so the agent genuinely moves to the next-best candidate.
    """
    scores: dict[str, float] = ctx.artifacts.get("version_scores") or {}
    labels: dict[str, str] = ctx.artifacts.get("version_labels") or {}
    tried: list[str] = ctx.artifacts.setdefault("tried_bases", [])
    pinned = ctx.base_resume_version_id

    chosen: str | None = None
    if pinned and pinned in scores and pinned not in tried:
        chosen = pinned
    else:
        remaining = {k: v for k, v in scores.items() if k not in tried}
        if remaining:
            order = {k: i for i, k in enumerate(scores)}  # oldest -> newest
            # best score wins; on a tie prefer the newest version
            chosen = max(remaining, key=lambda k: (remaining[k], order[k]))

    if chosen is None:
        return {"base_version": None, "score": 0.0, "reason": "no untried candidate versions left"}

    tried.append(chosen)
    ctx.artifacts["base_version_id"] = chosen
    ctx.artifacts.pop("current_version_id", None)  # restart from the new base
    return {
        "base_version": chosen,
        "label": labels.get(chosen),
        "score": scores[chosen],
        "pinned_by_user": chosen == pinned,
        "versions_considered": len(scores),
    }


async def ingest_resume(ctx: Any) -> dict[str, Any]:
    """Read the chosen resume and bring its facts into the profile.

    ResumeForge tailors a resume from a structured snapshot plus the profile.  An
    uploaded PDF/DOCX only has text, so this step (1) structures that text and
    (2) copies what the resume itself says - skills, projects, experience - into
    the profile so the Truth Guard treats them as the candidate's own evidence.
    Nothing is invented: every item comes from the resume text.

    This step is best-effort: if the resume cannot be read or the profile cannot
    be updated, the run carries on with what it has and says why in the result.
    """
    empty = {"sections_read": [], "skills_added": [], "projects_added": [], "experience_added": [],
             "snapshot_filled": False}
    version_id = ctx.artifacts.get("base_version_id")
    if not version_id:
        return {**empty, "note": "no base resume version selected"}
    rv = await ctx.db.get(ResumeVersion, uuid.UUID(str(version_id)))
    text = (rv.extracted_text if rv is not None else "") or ""
    if not text.strip():
        return {**empty, "note": "the selected resume has no readable text"}

    try:
        snap = read_resume(text)
    except Exception as exc:  # noqa: BLE001 - reading is best-effort
        return {**empty, "note": f"could not structure the resume: {exc}"}
    sections = [k for k in ("summary", "skills", "experience", "projects", "education", "achievements") if snap.get(k)]

    skills_added: list[str] = []
    projects_added: list[str] = []
    experiences_added: list[str] = []
    snapshot_filled = False
    note = ""
    try:
      async with ctx.db.begin_nested():  # SAVEPOINT: a failure must not expire the caller's objects
        existing = rv.structured_snapshot or {}
        # only trust the parse when it found real structure (>= 2 sections)
        if len(sections) >= 2 and not (existing.get("skills") or existing.get("projects") or existing.get("experience")):
            rv.structured_snapshot = snap
            snapshot_filled = True

        profile = await _load_profile_full(ctx)
        # Mutual exclusion across workers: only one run at a time may update this profile
        # (row lock on Postgres, held until commit), so two workers cannot add duplicates.
        await ctx.db.execute(select(Profile.id).where(Profile.id == profile.id).with_for_update())
        profile = await _load_profile_full(ctx)
        normalizer = truth_guard_service.normalizer

        def norm(name: str) -> str:
            return normalizer.normalize(name).normalized_skill.lower()

        have_skills = {norm(s.name) for s in profile.skills if s.name}
        found = list(snap["skills"]) + truth_guard_service.extract_candidate_skills_in_text(text)
        for name in found:
            key = norm(name)
            if key and key not in have_skills:
                have_skills.add(key)
                skills_added.append(name)
                ctx.db.add(
                    Skill(
                        profile_id=profile.id, name=name, normalized_name=key, category="TECHNICAL",
                        source="USER_PROVIDED", confidence=1.0,
                    )
                )

        have_projects = {(p.name or "").strip().lower() for p in profile.projects}
        for p in snap["projects"]:
            name = p["title"].split(" | ")[0].strip()
            if name and name.lower() not in have_projects:
                have_projects.add(name.lower())
                blob = " ".join([p.get("description", "")] + list(p.get("bullets") or []))
                projects_added.append(name)
                ctx.db.add(
                    Project(
                        profile_id=profile.id, name=name, description=blob.strip() or None,
                        technologies=sorted(set(truth_guard_service.extract_candidate_skills_in_text(name + " " + blob))),
                    )
                )

        have_exp = {((e.title or "").lower(), (e.company or "").lower()) for e in profile.experiences}
        for e in snap["experience"]:
            role = (e.get("role") or "").strip()
            company = (e.get("company") or "").split(" | ")[0].strip() or "Not stated"
            if role and (role.lower(), company.lower()) not in have_exp:
                have_exp.add((role.lower(), company.lower()))
                experiences_added.append(role)
                ctx.db.add(
                    Experience(
                        profile_id=profile.id, company=company, title=role,
                        description=(e.get("description") or None), achievements=list(e.get("bullets") or []),
                        source="USER_PROVIDED", confidence=1.0,
                    )
                )
        await ctx.db.flush()
      await ctx.db.commit()
    except Exception as exc:  # noqa: BLE001 - never fail the run over the import
        skills_added, projects_added, experiences_added, snapshot_filled = [], [], [], False
        note = f"could not update the profile from the resume: {type(exc).__name__}: {exc}"[:300]

    ctx.artifacts["ingested"] = {"skills": skills_added, "projects": projects_added, "experience": experiences_added}
    out = {
        "sections_read": sections,
        "skills_added": skills_added,
        "projects_added": projects_added,
        "experience_added": experiences_added,
        "snapshot_filled": snapshot_filled,
    }
    if note:
        out["note"] = note
    return out


async def tailor_resume(ctx: Any) -> dict[str, Any]:
    """Generate suggestions; Truth Guard judges each one before it can be applied."""
    version_id = _working_version_id(ctx)
    rv = await ctx.db.get(ResumeVersion, uuid.UUID(version_id))
    if rv is None:
        raise ValueError(f"Resume version {version_id} not found")
    jd = await _load_job_full(ctx)
    profile = await _load_profile_full(ctx)

    job = await resume_tailoring_service.create_tailoring_job(
        db=ctx.db,
        user_id=_uid(ctx),
        resume_version=rv,
        job_description=jd,
        profile=profile,
    )

    known_blocked: list[str] = ctx.artifacts.setdefault("blocked_claims", [])
    applicable: list[Any] = []
    new_blocked: list[dict[str, Any]] = []
    needs_review = 0
    for sug in job.suggestions:
        status = sug.truth_guard_status
        if status in APPLICABLE_STATUSES:
            applicable.append(sug)
        elif status in BLOCKING_STATUSES:
            # A claim is reported once.  After the agent drops it (drop_claim),
            # it is simply never applied and no longer blocks the run.
            if sug.proposed_content not in known_blocked:
                known_blocked.append(sug.proposed_content)
                new_blocked.append(
                    {
                        "text": sug.proposed_content[:240],
                        "truth_guard_status": status,
                        "reason": sug.truth_guard_reason,
                        "simulated": False,
                    }
                )
        else:
            needs_review += 1  # REQUIRES_REVIEW: never auto-applied

    simulated = False
    if ctx.artifacts.pop("_inject_unsupported_claim", False):
        simulated = True
        kb = truth_guard_service.build_candidate_knowledge_base(profile=profile, resume_version=rv)
        verdict = truth_guard_service.validate_suggestion(
            section="EXPERIENCE",
            suggestion_type="REPHRASE",
            original_content=None,
            proposed_content=INJECTED_CLAIM,
            knowledge_base=kb,
        )
        if verdict.status != "VERIFIED" and INJECTED_CLAIM not in known_blocked:
            known_blocked.append(INJECTED_CLAIM)
            new_blocked.append(
                {
                    "text": INJECTED_CLAIM,
                    "truth_guard_status": verdict.status,
                    "reason": verdict.reason,
                    "simulated": True,
                }
            )

    ids = [str(s.id) for s in applicable]
    ctx.artifacts["tailoring"] = {
        "version_id": version_id,
        "applicable_ids": ids,
        "applicable_count": len(ids),
    }
    return {
        "tailoring_job_id": str(job.id),
        "base_version_id": version_id,
        "generated": len(job.suggestions),
        "suggestions": [s.proposed_content[:200] for s in applicable],
        "applicable_ids": ids,
        "applicable_count": len(ids),
        "needs_review_count": needs_review,
        "blocked": new_blocked,
        "simulated_fault": simulated,
    }


async def apply_suggestions(ctx: Any) -> dict[str, Any]:
    """Apply the Truth-Guard-approved suggestions as a new immutable resume version."""
    tailoring = ctx.artifacts.get("tailoring") or {}
    ids: list[str] = tailoring.get("applicable_ids", [])
    version_id = tailoring.get("version_id") or _working_version_id(ctx)

    if not ids:
        # Nothing grounded to change: keep the current version, say so honestly.
        return {
            "new_version_id": None,
            "skipped": True,
            "reason": "no grounded suggestions to apply",
            "result_version_id": version_id,
        }

    # Imported here to avoid a circular import at app start-up.
    from app.api.v1.endpoints.tailoring import apply_suggestions as apply_endpoint

    resp = await apply_endpoint(
        version_id=uuid.UUID(version_id),
        payload=ApplySuggestionsRequest(
            suggestion_ids=[uuid.UUID(i) for i in ids],
            change_summary=(
                f"Career Agent run {ctx.run_id}: applied {len(ids)} "
                "Truth Guard-verified suggestions"
            ),
            trigger_match=False,  # verify_match does the scoring itself
        ),
        db=ctx.db,
    )

    new_id = str(resp.new_version_id)
    ctx.artifacts["current_version_id"] = new_id
    ctx.artifacts.setdefault("created_versions", []).append(new_id)
    return {
        "new_version_id": new_id,
        "version_number": resp.version_number,
        "parent_version_id": str(resp.parent_version_id),
        "accepted_count": resp.accepted_count,
        "similarity_ratio": resp.diff.similarity_ratio,
        "added_lines": resp.diff.added_lines,
        "removed_lines": resp.diff.removed_lines,
        "result_version_id": new_id,
    }


async def verify_match(ctx: Any) -> dict[str, Any]:
    """Score the resume version the agent produced and list per-requirement gaps."""
    version_id = _working_version_id(ctx)
    match = await JobService(ctx.db).match_job(
        _job_uuid(ctx),
        JobMatchRequest(target_type="RESUME_VERSION", resume_version_id=uuid.UUID(version_id)),
        _uid(ctx),
    )
    if match is None:
        raise ValueError(f"Could not match job {ctx.job_id}")

    stmt = (
        select(JobMatchItem, JobRequirement)
        .join(JobRequirement, JobRequirement.id == JobMatchItem.requirement_id)
        .where(JobMatchItem.job_match_id == match.id)
    )
    rows = (await ctx.db.execute(stmt)).all()
    items: list[dict[str, Any]] = []
    for item, req in rows:
        if not _is_meaningful(req):
            continue
        items.append(
            {
                "label": req.extracted_skill or req.text[:80],
                "required": req.importance == "REQUIRED",
                "matched": item.status in ("MATCHED", "PARTIAL"),
                "status": item.status,
                "score": item.score,
            }
        )

    tailoring = ctx.artifacts.get("tailoring") or {}
    score = float(match.overall_score)
    ctx.artifacts["best_score_pct"] = max(score, float(ctx.artifacts.get("best_score_pct", 0.0)))
    return {
        "match_score": score,
        "match_id": str(match.id),
        "version_id": version_id,
        "breakdown": match.breakdown_scores,
        "match_items": items,
        "grounded_suggestions": bool(tailoring.get("applicable_count")),
        "unsupported_claims": [],
    }
