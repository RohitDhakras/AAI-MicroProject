"""Resume Tailoring Service for ResumeForge Phase 3.

Coordinates AI and rule-grounded tailoring of resume sections,
integrates Truth Guard validation, evidence graph attribution,
and enforces prompt versioning.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.job_description import JobDescription
from app.models.profile import Profile
from app.models.resume_version import ResumeVersion
from app.models.tailoring import (
    ResumeSuggestion,
    ResumeTailoringJob,
    SuggestionEvidence,
)
from app.services.normalizer import skill_normalizer
from app.services.truth_guard import truth_guard_service

logger = logging.getLogger(__name__)

TAILORING_PROMPT_V1 = """System: You are ResumeForge Tailoring Engine.
Your goal is to tailor the candidate's resume for the target job description.
MANDATORY RULES:
1. Candidate's Master Career Profile is the sole source of truth.
2. NEVER invent experience, skills, certifications, companies, job titles, or metrics.
3. Every suggestion must be grounded in candidate facts.
4. Output structured section-level suggestions with explicit types: EMPHASIZE, REPHRASE, REORDER, REMOVE, ADD_FROM_PROFILE.
"""

TRUTH_GUARD_PROMPT_V1 = """System: You are ResumeForge Truth Guard.
Audit candidate resume suggestions for hallucinated entities, unverified metrics, and ungrounded claims.
Flag any claim lacking candidate profile evidence.
"""



FOCUS_LINE_PREFIX = "Also works with"


def _join_naturally(names: list[str]) -> str:
    """"A, B and C" instead of "A, B, C"."""
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _strip_previous_focus_line(summary: str) -> str:
    """Remove a focus line added by an earlier tailoring run, so re-runs don't stack them."""
    if FOCUS_LINE_PREFIX in summary:
        summary = summary.split(FOCUS_LINE_PREFIX, 1)[0]
    return summary.strip()


def _skill_name(skill: str) -> str:
    """Proper spelling of a skill ("jwt" -> "JWT", "node.js" -> "Node.js")."""
    from app.services.normalizer import skill_normalizer

    try:
        return skill_normalizer.normalize(skill).normalized_skill or skill
    except Exception:  # noqa: BLE001
        return skill


def _experience_line(skill: str, exp: dict) -> str:
    """'Used React as Web Development Intern at Example Tech.' without dates or unknown companies."""
    role = _clean_title(str(exp.get("role") or "")).split(" - ")[0].strip() or "a team member"
    company = _clean_title(str(exp.get("company") or ""))
    if company.lower() in ("", "not stated", "company", "unknown"):
        return f"Used {_skill_name(skill)} as {role}."
    return f"Used {_skill_name(skill)} as {role} at {company}."


def _evidence_sentence(text: str, skill: str) -> str | None:
    """The candidate's own sentence that mentions the skill (their words, so it stays truthful)."""
    import re

    for part in re.split(r"(?<=[.!?])\s+|\n+|\s*[\u2022\-]\s+", text or ""):
        part = part.strip(" .")
        if 12 <= len(part) <= 220 and skill.lower() in part.lower():
            return part[0].upper() + part[1:] + "."
    return None


def _clean_title(title: str) -> str:
    """Project title without dates or extra parts ("Notes App (Jan 2025 - Mar 2025) | x" -> "Notes App")."""
    import re

    title = str(title).split(" | ")[0]
    title = re.sub(r"\s*\([^)]*\d{4}[^)]*\)\s*", " ", title)
    return re.sub(r"\s{2,}", " ", title).strip() or str(title)

class ResumeTailoringService:
    """Orchestrates candidate resume tailoring, grounding, and Truth Guard safety verification."""

    def __init__(self) -> None:
        self.normalizer = skill_normalizer
        self.truth_guard = truth_guard_service

    async def create_tailoring_job(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        resume_version: ResumeVersion,
        job_description: JobDescription,
        profile: Profile,
        existing_job_match: Any | None = None,
    ) -> ResumeTailoringJob:
        """Executes full tailoring pipeline, persists job, suggestions, and evidence."""
        # Create Job record
        job = ResumeTailoringJob(
            user_id=user_id,
            resume_version_id=resume_version.id,
            job_description_id=job_description.id,
            status="PROCESSING",
            prompt_version="TAILORING_PROMPT_V1",
            model_metadata={
                "provider": "ResumeForge Grounded Engine",
                "version": "1.0",
                "truth_guard_prompt": "TRUTH_GUARD_PROMPT_V1",
            },
        )
        db.add(job)
        await db.flush()

        try:
            # Build Candidate Knowledge Base for Truth Guard
            kb = self.truth_guard.build_candidate_knowledge_base(
                profile=profile,
                resume_version=resume_version,
            )

            # Generate Grounded Suggestions
            raw_suggestions = self._generate_grounded_suggestions(
                job_description=job_description,
                resume_version=resume_version,
                profile=profile,
                kb=kb,
            )

            # Evaluate each suggestion through Truth Guard
            for raw_sug in raw_suggestions:
                evaluation = self.truth_guard.validate_suggestion(
                    section=raw_sug["section"],
                    suggestion_type=raw_sug["suggestion_type"],
                    original_content=raw_sug.get("original_content"),
                    proposed_content=raw_sug["proposed_content"],
                    knowledge_base=kb,
                    supporting_evidence=raw_sug.get("evidence", []),
                )

                # Create Suggestion ORM model
                sug_orm = ResumeSuggestion(
                    tailoring_job_id=job.id,
                    resume_version_id=resume_version.id,
                    section=raw_sug["section"],
                    suggestion_type=raw_sug["suggestion_type"],
                    original_content=raw_sug.get("original_content"),
                    proposed_content=raw_sug["proposed_content"],
                    reason=raw_sug["reason"],
                    confidence=evaluation.overall_confidence,
                    status="PENDING",
                    truth_guard_status=evaluation.status,
                    truth_guard_reason=evaluation.reason,
                    claim_breakdown_json=[
                        {
                            "claim_text": c.claim_text,
                            "status": c.status,
                            "reasons": c.reasons,
                            "detected_metrics": c.detected_metrics,
                            "unsupported_metrics": c.unsupported_metrics,
                            "detected_skills": c.detected_skills,
                            "unsupported_skills": c.unsupported_skills,
                        }
                        for c in evaluation.claims
                    ],
                )
                db.add(sug_orm)
                await db.flush()

                # Add Evidence items
                for ev in evaluation.supported_evidence:
                    ev_id = None
                    if ev.get("evidence_id"):
                        try:
                            ev_id = uuid.UUID(str(ev["evidence_id"]))
                        except Exception:
                            ev_id = None

                    ev_orm = SuggestionEvidence(
                        suggestion_id=sug_orm.id,
                        evidence_type=ev.get("evidence_type", "SKILL"),
                        evidence_id=ev_id,
                        source=ev.get("source", "USER_PROVIDED"),
                        supporting_text=ev.get("supporting_text"),
                        confidence=ev.get("confidence", 1.0),
                    )
                    db.add(ev_orm)

            job.status = "COMPLETED"
            await db.commit()

            stmt_job = (
                select(ResumeTailoringJob)
                .options(
                    selectinload(ResumeTailoringJob.suggestions).selectinload(ResumeSuggestion.evidence_items)
                )
                .where(ResumeTailoringJob.id == job.id)
            )
            res_job = await db.execute(stmt_job)
            return res_job.scalar_one()

        except Exception as ex:
            logger.exception("Tailoring job failed")
            job.status = "FAILED"
            job.error_detail = str(ex)
            await db.commit()
            raise

    def _generate_grounded_suggestions(
        self,
        job_description: JobDescription,
        resume_version: ResumeVersion,
        profile: Profile,
        kb: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Generates grounded recommendations based purely on factual overlap between candidate and JD."""
        suggestions: list[dict[str, Any]] = []

        # 1. Target JD Skills and Requirements
        jd_skills: list[str] = []
        if hasattr(job_description, "skills") and job_description.skills:
            for skr in job_description.skills:
                jd_skills.append(getattr(skr, "normalized_skill", "") or getattr(skr, "skill_name", ""))
        elif hasattr(job_description, "skill_requirements") and job_description.skill_requirements:
            for skr in job_description.skill_requirements:
                jd_skills.append(getattr(skr, "normalized_name", "") or getattr(skr, "skill_name", ""))
        else:
            # Fallback extraction from raw text
            jd_skills = self.truth_guard.extract_candidate_skills_in_text(job_description.raw_text)

        jd_skills_normalized: set[str] = {
            self.normalizer.normalize(s).normalized_skill.lower() for s in jd_skills if s
        }

        # Candidate current resume skills
        snapshot = resume_version.structured_snapshot or {}
        resume_skills_raw = snapshot.get("skills", [])
        if isinstance(resume_skills_raw, str):
            resume_skills_list = [s.strip() for s in resume_skills_raw.split(",") if s.strip()]
        elif isinstance(resume_skills_raw, list):
            resume_skills_list = [str(s).strip() for s in resume_skills_raw if s]
        else:
            resume_skills_list = []

        resume_skills_norm: set[str] = {
            self.normalizer.normalize(s).normalized_skill.lower() for s in resume_skills_list
        }

        # Candidate profile skills
        profile_skills = kb.get("skill_records", [])

        # --- A. SKILLS SECTION: ADD_FROM_PROFILE ---
        # Find skills that candidate has in Profile, but are NOT on current resume version, and ARE requested by the JD!
        for p_skill in profile_skills:
            norm_name = p_skill["normalized"].lower()
            if norm_name in jd_skills_normalized and norm_name not in resume_skills_norm:
                suggestions.append({
                    "section": "SKILLS",
                    "suggestion_type": "ADD_FROM_PROFILE",
                    "original_content": None,
                    "proposed_content": p_skill["name"],
                    "reason": f"Add '{p_skill['name']}' from your profile skills. It is requested in the job description and missing from this resume version.",
                    "evidence": [
                        {
                            "evidence_type": "SKILL",
                            "evidence_id": p_skill["id"],
                            "source": "USER_PROVIDED",
                            "supporting_text": f"Found in Master Career Profile under {p_skill.get('category', 'skills')}",
                            "confidence": 1.0,
                        }
                    ],
                })

        # --- B. SKILLS SECTION: REORDER / EMPHASIZE ---
        # Put verified skills relevant to target job at the beginning of the skills list
        # Order matched skills the way the job lists them, so the job's main skills come first.
        jd_skill_order: dict[str, int] = {}
        for jd_skill in jd_skills:
            normalized_jd_skill = self.normalizer.normalize(jd_skill).normalized_skill.lower() if jd_skill else ""
            if normalized_jd_skill and normalized_jd_skill not in jd_skill_order:
                jd_skill_order[normalized_jd_skill] = len(jd_skill_order)
        relevant_matched = [s for s in resume_skills_list if self.normalizer.normalize(s).normalized_skill.lower() in jd_skills_normalized]
        relevant_matched.sort(key=lambda s: jd_skill_order.get(self.normalizer.normalize(s).normalized_skill.lower(), len(jd_skill_order)))
        if relevant_matched and len(resume_skills_list) > 2:
            reordered = relevant_matched + [s for s in resume_skills_list if s not in relevant_matched]
            if reordered != resume_skills_list:
                suggestions.append({
                    "section": "SKILLS",
                    "suggestion_type": "REORDER",
                    "original_content": ", ".join(resume_skills_list),
                    "proposed_content": ", ".join(reordered),
                    "reason": "Promote key skills relevant to this job description to the front of your technical skills section.",
                    "evidence": [],
                })

        # --- C. SUMMARY SECTION: EMPHASIZE / REPHRASE ---
        current_summary = snapshot.get("summary") or ""
        job_title = job_description.title or "Target Role"
        years_exp = kb.get("years_of_experience", 0.0)

        # Build grounded summary statement
        matching_top_skills = [s for s in relevant_matched[:4]]
        if not matching_top_skills and profile_skills:
            matching_top_skills = [p["name"] for p in profile_skills[:3]]

        # Truthful wording only: no "proven track record" or "production software" for a student.
        skills_text = _join_naturally([_skill_name(s) for s in matching_top_skills])
        own_summary = _strip_previous_focus_line(current_summary)
        if own_summary:
            # Keep the student's own words; add one short line naming the job's skills the
            # summary doesn't mention yet (all of them are already on the resume).
            not_yet_named = [
                _skill_name(s) for s in relevant_matched
                if _skill_name(s).lower() not in own_summary.lower()
            ][:4]
            proposed_summary = (
                f"{own_summary.rstrip()} {FOCUS_LINE_PREFIX} {_join_naturally(not_yet_named)}."
                if not_yet_named else own_summary
            )
        elif years_exp >= 1:
            proposed_summary = f"Developer with {int(years_exp)}+ years of experience" + (f" in {skills_text}." if skills_text else ".")
        else:
            proposed_summary = "Developer with hands-on project experience" + (f" in {skills_text}." if skills_text else ".")

        if proposed_summary.strip() != current_summary.strip():
            suggestions.append({
                "section": "SUMMARY",
                "suggestion_type": "EMPHASIZE" if current_summary else "ADD_FROM_PROFILE",
                "original_content": current_summary if current_summary else None,
                "proposed_content": proposed_summary,
                "reason": f"Align professional summary to focus on {job_title} responsibilities and key verified technical skills.",
                "evidence": [
                    {
                        "evidence_type": "SKILL",
                        "evidence_id": p_skill["id"] if profile_skills else None,
                        "source": "USER_PROVIDED",
                        "supporting_text": "Tailored from candidate profile skills and verified experience years.",
                        "confidence": 0.95,
                    }
                ],
            })

        # --- D. EXPERIENCE SECTION: REPHRASE ---
        # Look for candidate experience bullets that mention tools in the JD, and emphasize their impact
        experiences = kb.get("experiences", [])
        # A skill the resume already shows needs no extra line: only bring in profile evidence the
        # resume does not mention yet (re-stating it adds noise and does not change the match).
        resume_lower = (resume_version.extracted_text or "").lower()
        for exp in experiences:
            # Check if this experience overlaps with target job
            for sk in sorted(jd_skills_normalized):
                if sk in exp["text"].lower() and sk not in resume_lower:
                    # Suggest highlighting this experience
                    suggestions.append({
                        "section": "EXPERIENCE",
                        "suggestion_type": "EMPHASIZE",
                        "original_content": f"Experience as {exp['role']} at {exp['company']}",
                        "proposed_content": _evidence_sentence(exp["text"], sk) or _experience_line(sk, exp),
                        "reason": f"Highlight verified {_skill_name(sk)} usage in your role at {exp['company']} to directly address target job requirements.",
                        "evidence": [
                            {
                                "evidence_type": "EXPERIENCE",
                                "evidence_id": exp["id"],
                                "source": "USER_PROVIDED",
                                "supporting_text": f"Grounded in candidate experience at {exp['company']}",
                                "confidence": 0.95,
                            }
                        ],
                    })
                    break  # 1 suggestion per experience item

        # --- E. PROJECTS SECTION: EMPHASIZE ---
        projects = kb.get("projects", [])
        for proj in projects:
            for sk in sorted(jd_skills_normalized):
                if sk in proj["text"].lower() and sk not in resume_lower:
                    suggestions.append({
                        "section": "PROJECTS",
                        "suggestion_type": "EMPHASIZE",
                        "original_content": f"Project: {proj['title']}",
                        "proposed_content": _evidence_sentence(proj["text"], sk)
                        or f"Built {_clean_title(proj['title'])} using {_skill_name(sk)}.",
                        "reason": f"Elevate project '{proj['title']}' demonstrating hands-on experience with {_skill_name(sk)}.",
                        "evidence": [
                            {
                                "evidence_type": "PROJECT",
                                "evidence_id": proj["id"],
                                "source": "USER_PROVIDED",
                                "supporting_text": f"Grounded in verified project '{proj['title']}'",
                                "confidence": 0.95,
                            }
                        ],
                    })
                    break

        # never offer the same sentence twice
        seen: set[str] = set()
        unique = []
        for sug in suggestions:
            key = str(sug.get("proposed_content", "")).strip().lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(sug)
        return unique


resume_tailoring_service = ResumeTailoringService()
