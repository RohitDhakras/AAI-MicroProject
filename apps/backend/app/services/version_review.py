"""Version Review agent: compares two resume versions and audits the newer one.

What it answers for the student:
  1. Which version is better for a job, and by how much?
  2. Which changes helped, which made no difference, and which hurt?
  3. Did the tailoring agent invent anything? Every new or changed line is checked
     against the student's own profile and the older version (the Truth Guard).

It works as a small plan-act-check loop. Each step is recorded in ``steps`` so the
screen (and an examiner) can see what the agent did and why it reached its verdict.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.job_description import JobDescription
from app.models.job_match import JobMatchItem
from app.models.job_requirement import JobRequirement
from app.models.profile import Profile
from app.models.resume import Resume
from app.models.resume_version import ResumeVersion
from app.schemas.job import JobMatchRequest
from app.services.diff_service import diff_service
from app.services.job_service import JobService
from app.services.normalizer import skill_normalizer
from app.services.truth_guard import truth_guard_service

# Lines that are section headings or layout, not claims about the student.
_HEADING_LINE = re.compile(r"^[A-Z][A-Z &/,\-]{2,60}$")
_SECTION_WORDS = {
    "summary", "professional summary", "skills", "technical skills", "experience", "projects",
    "education", "achievements", "certifications", "internship",
}

# Verdict labels for a single change, from best to worst.
HELPS_MATCH = "helps_match"          # true, and adds a skill or keyword the job asks for
SAFE_NEUTRAL = "safe"                # true, but makes no difference to this job
NEEDS_REVIEW = "needs_review"        # partly supported: a person should check it
HALLUCINATION = "possible_hallucination"  # a skill, number or claim with no proof in the profile
LOST_KEYWORD = "lost_job_keyword"    # a removed line that held something the job asks for


class SimpleEvidence:
    """Minimal stand-in for matching evidence when judging a version's own education lines."""

    def __init__(self, text: str) -> None:
        self.text_content = text
        self.entity_name = "this resume's education section"


class VersionReviewError(ValueError):
    """Raised for input the review cannot work with (wrong ids, versions of other people)."""


def _is_content_line(line: str) -> bool:
    text = line.strip().lstrip("•-* ").strip()
    if len(text) < 3:
        return False
    if _HEADING_LINE.match(text) or text.lower().rstrip(":") in _SECTION_WORDS:
        return False
    return True


def _flatten(text: str) -> str:
    """Lowercase words only (no bullets, punctuation or line breaks), for "was it already there?" checks.

    "Intern - Acme (Jun 2025)" and "Intern, Acme (Jun 2025)" flatten to the same text, so a change in
    punctuation alone is not reported as a change.
    """
    text = re.sub(r"[^a-z0-9+#.]+", " ", text.lower())
    text = re.sub(r"(?<![a-z0-9])\.|\.(?![a-z0-9])", " ", text)  # keep dots only inside words like node.js
    return re.sub(r"\s+", " ", text).strip()


def _normalized_skills_in(text: str) -> set[str]:
    found = truth_guard_service.extract_candidate_skills_in_text(text)
    return {skill_normalizer.normalize(skill).normalized_skill.lower() for skill in found if skill}


class VersionReviewAgent:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------------ loading
    async def _load_version(self, user_id: uuid.UUID, resume_id: uuid.UUID, version_id: uuid.UUID) -> ResumeVersion:
        stmt = (
            select(ResumeVersion)
            .join(Resume, Resume.id == ResumeVersion.resume_id)
            .where(ResumeVersion.id == version_id, Resume.id == resume_id, Resume.user_id == user_id)
        )
        version = (await self.db.execute(stmt)).scalars().first()
        if version is None:
            raise VersionReviewError(f"Version {version_id} not found in this resume.")
        return version

    async def _load_profile(self, user_id: uuid.UUID) -> Profile | None:
        stmt = (
            select(Profile)
            .options(
                selectinload(Profile.skills),
                selectinload(Profile.experiences),
                selectinload(Profile.projects),
                selectinload(Profile.educations),
                selectinload(Profile.certifications),
            )
            .where(Profile.user_id == user_id)
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def _load_job(self, user_id: uuid.UUID, job_id: uuid.UUID) -> JobDescription:
        stmt = (
            select(JobDescription)
            .options(selectinload(JobDescription.skills), selectinload(JobDescription.requirements))
            .where(JobDescription.id == job_id, JobDescription.user_id == user_id)
        )
        job = (await self.db.execute(stmt)).scalars().first()
        if job is None:
            raise VersionReviewError("Job not found.")
        return job

    @staticmethod
    def _text_of(version: ResumeVersion) -> str:
        return version.extracted_text or diff_service.render_snapshot_to_text(version.structured_snapshot or {})

    # ------------------------------------------------------------------ scoring
    async def _score(self, user_id: uuid.UUID, job_id: uuid.UUID, version_id: uuid.UUID) -> tuple[float | None, list[str]]:
        """Match score of one version against the job, plus the requirements it still misses."""
        match = await JobService(self.db).match_job(
            job_id, JobMatchRequest(target_type="RESUME_VERSION", resume_version_id=version_id), user_id
        )
        if match is None:
            return None, []
        stmt = (
            select(JobMatchItem, JobRequirement)
            .join(JobRequirement, JobRequirement.id == JobMatchItem.requirement_id)
            .where(JobMatchItem.job_match_id == match.id)
        )
        missing: list[str] = []
        for item, requirement in (await self.db.execute(stmt)).all():
            if item.status in ("MATCHED", "PARTIAL"):
                continue
            label = (requirement.extracted_skill or requirement.text[:80]).strip().rstrip(".")
            if label and label not in missing:
                missing.append(label)
        return round(float(match.overall_score), 1), missing

    # ------------------------------------------------------------------ resume-only coverage
    @staticmethod
    def _resume_coverage(job: JobDescription, version_text: str) -> dict[str, Any]:
        """How much of what the job asks for THIS version's text shows (0-100).

        The profile-based match is the same for every version of one resume, because it mostly
        reads the student's profile. This score reads only the version itself, so it moves when the
        tailoring adds, moves or removes something the job wants.
        Skill requirements count when the skill appears in the text; education requirements are
        judged by degree level and field. Soft requirements ("good communication") are left out:
        no resume text can prove them either way.
        """
        from app.services.matching_engine import _education_verdict

        text_skills = _normalized_skills_in(version_text)
        flat_text = _flatten(version_text)
        education_lines = [line for line in version_text.splitlines()
                           if re.search(r"engineering|bachelor|master|b\.?\s?tech|b\.\s?e\.|degree|b\.?\s?sc|university|institute|college",
                                        line, re.IGNORECASE)]
        total_weight = covered_weight = 0.0
        covered: list[str] = []
        missing: list[str] = []
        for requirement in job.requirements or []:
            weight = 1.0 if requirement.importance == "REQUIRED" else 0.5 if requirement.importance == "PREFERRED" else 0.75
            category = (requirement.category or "").upper()
            if category == "EDUCATION":
                label = "Degree: " + (requirement.text or "")[:60]
                evidence = SimpleEvidence(" ".join(education_lines))
                status = _education_verdict(requirement.text or "", [(evidence.text_content, evidence)])[0] if education_lines else "MISSING"
                credit = 1.0 if status == "MATCHED" else 0.5 if status == "PARTIAL" else 0.0
            else:
                wanted = set(_normalized_skills_in(requirement.text or ""))
                if requirement.extracted_skill:
                    wanted.add(skill_normalizer.normalize(requirement.extracted_skill).normalized_skill.lower())
                wanted.discard("")
                # "React.js" / "Node.js" name a framework, not a separate JavaScript requirement
                if "javascript" in wanted and not re.search(r"\b(javascript|es6|ecmascript)\b", requirement.text or "", re.IGNORECASE):
                    wanted.discard("javascript")
                if not wanted:
                    continue  # soft or vague requirement: not decidable from resume text
                shown = {skill for skill in wanted if skill in text_skills or skill in flat_text}
                if re.search(r"\b(or|either|such as)\b", requirement.text or "", re.IGNORECASE):
                    credit = 1.0 if shown else 0.0  # "MongoDB or another NoSQL database": one is enough
                else:
                    credit = len(shown) / len(wanted)
                label = ", ".join(sorted(wanted))
            total_weight += weight
            covered_weight += weight * credit
            (covered if credit >= 0.5 else missing).append(label)
        percent = round(100.0 * covered_weight / total_weight, 1) if total_weight else None
        # one label per skill set, keep order
        return {"percent": percent, "covered": list(dict.fromkeys(covered)), "missing": list(dict.fromkeys(missing))}

    # ------------------------------------------------------------------ the review
    async def review(
        self,
        user_id: uuid.UUID,
        resume_id: uuid.UUID,
        base_version_id: uuid.UUID,
        compare_version_id: uuid.UUID,
        job_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        if base_version_id == compare_version_id:
            raise VersionReviewError("Pick two different versions to compare.")
        steps: list[dict[str, str]] = []

        # Step 1: load both versions (only the caller's own)
        base = await self._load_version(user_id, resume_id, base_version_id)
        compare = await self._load_version(user_id, resume_id, compare_version_id)
        base_text, compare_text = self._text_of(base), self._text_of(compare)
        steps.append({"step": "load", "detail": f"Loaded {base.version_number} (older) and {compare.version_number} (newer)."})

        # Step 2: find what changed, line by line
        diff = diff_service.compute_text_diff(base_text, compare_text)
        base_flat, compare_flat = _flatten(base_text), _flatten(compare_text)
        # A line that only moved or was re-wrapped is not a change in content: skip it.
        added_lines = [d["content"] for d in diff["line_diffs"]
                       if d["type"] == "ADD" and _is_content_line(d["content"]) and _flatten(d["content"]) not in base_flat]
        removed_lines = [d["content"] for d in diff["line_diffs"]
                         if d["type"] == "REMOVE" and _is_content_line(d["content"]) and _flatten(d["content"]) not in compare_flat]
        steps.append({
            "step": "diff",
            "detail": f"{len(added_lines)} lines added or changed, {len(removed_lines)} removed "
                      f"({diff['similarity_ratio']}% of the text is the same).",
        })

        # Step 3: build the evidence the new lines must be backed by (profile + older version)
        profile = await self._load_profile(user_id)
        knowledge_base = truth_guard_service.build_candidate_knowledge_base(profile, base)
        steps.append({
            "step": "evidence",
            "detail": f"Evidence: {len(knowledge_base['skill_records'])} profile skills, "
                      f"{len(knowledge_base['projects'])} projects, {len(knowledge_base['experiences'])} roles, "
                      f"plus the text of {base.version_number}.",
        })

        # Step 4: what the job asks for (optional)
        job_skills: set[str] = set()
        job = None
        if job_id is not None:
            job = await self._load_job(user_id, job_id)
            for skill in job.skills or []:
                name = getattr(skill, "normalized_skill", "") or getattr(skill, "skill_name", "")
                if name:
                    job_skills.add(skill_normalizer.normalize(name).normalized_skill.lower())
            if not job_skills:
                job_skills = _normalized_skills_in(job.raw_text or "")
            steps.append({"step": "job", "detail": f"The job '{job.title}' asks for {len(job_skills)} skills."})

        # Step 5: check every new line (Truth Guard) and rate it
        changes: list[dict[str, Any]] = []
        for line in added_lines:
            check = truth_guard_service.validate_suggestion(
                section="RESUME", suggestion_type="EMPHASIZE", original_content=None,
                proposed_content=line.strip(), knowledge_base=knowledge_base,
            )
            unsupported_skills = sorted({s for c in check.claims for s in c.unsupported_skills})
            unsupported_numbers = sorted({m for c in check.claims for m in c.unsupported_metrics})
            # only job skills this line brings in that the older version did not already show
            job_keywords = sorted(k for k in (_normalized_skills_in(line) & job_skills) if k not in base_flat) if job_skills else []

            if check.status == "UNSUPPORTED" or unsupported_skills or unsupported_numbers:
                verdict = HALLUCINATION
                problems = unsupported_skills + unsupported_numbers
                reason = ("Not backed by the profile: " + ", ".join(problems)) if problems else check.reason
            elif check.status in ("PARTIALLY_SUPPORTED", "REQUIRES_REVIEW"):
                verdict, reason = NEEDS_REVIEW, check.reason
            elif job_keywords:
                verdict, reason = HELPS_MATCH, "Adds what the job asks for: " + ", ".join(job_keywords)
            else:
                verdict, reason = SAFE_NEUTRAL, "Backed by the profile; adds nothing new for this job."
            changes.append({"kind": "added", "line": line.strip(), "verdict": verdict, "reason": reason})

        for line in removed_lines:
            lost = sorted(_normalized_skills_in(line) & job_skills) if job_skills else []
            still_present = [k for k in lost if k in compare_flat]
            lost = [k for k in lost if k not in still_present]
            if lost:
                changes.append({"kind": "removed", "line": line.strip(), "verdict": LOST_KEYWORD,
                                "reason": "Removed something the job asks for: " + ", ".join(lost)})
            else:
                changes.append({"kind": "removed", "line": line.strip(), "verdict": SAFE_NEUTRAL,
                                "reason": "Removed; nothing the job asks for was lost."})

        counts = {label: sum(1 for c in changes if c["verdict"] == label)
                  for label in (HELPS_MATCH, SAFE_NEUTRAL, NEEDS_REVIEW, HALLUCINATION, LOST_KEYWORD)}
        steps.append({
            "step": "audit",
            "detail": f"{counts[HELPS_MATCH]} helpful, {counts[SAFE_NEUTRAL]} neutral, {counts[NEEDS_REVIEW]} to review, "
                      f"{counts[HALLUCINATION]} possible hallucinations, {counts[LOST_KEYWORD]} lost job keywords.",
        })

        # Step 6: score both versions against the job.
        # Main number: how much of the job each VERSION's text shows (moves with real changes).
        # Context: the profile-based match, which is mostly the same for every version.
        scores: dict[str, Any] | None = None
        if job is not None:
            base_coverage = self._resume_coverage(job, base_text)
            compare_coverage = self._resume_coverage(job, compare_text)
            profile_base, _ = await self._score(user_id, job.id, base.id)
            profile_compare, _ = await self._score(user_id, job.id, compare.id)
            base_pct, compare_pct = base_coverage["percent"], compare_coverage["percent"]
            scores = {
                "base": base_pct, "compare": compare_pct,
                "change": round(compare_pct - base_pct, 1) if base_pct is not None and compare_pct is not None else None,
                "base_missing": base_coverage["missing"][:15], "compare_missing": compare_coverage["missing"][:15],
                "newly_covered": [m for m in compare_coverage["covered"] if m not in base_coverage["covered"]][:15],
                "newly_missing": [m for m in base_coverage["covered"] if m not in compare_coverage["covered"]][:15],
                "profile_base": profile_base, "profile_compare": profile_compare,
            }
            steps.append({"step": "score", "detail": f"Resume shows {base_pct}% of the job in {base.version_number} and "
                                                     f"{compare_pct}% in {compare.version_number} (profile match "
                                                     f"{profile_base}% / {profile_compare}%)."})

        # Step 7: decide
        better, verdict_text = self._decide(base, compare, counts, scores)
        steps.append({"step": "decide", "detail": verdict_text})

        return {
            "base_version": {"id": str(base.id), "label": base.version_number},
            "compare_version": {"id": str(compare.id), "label": compare.version_number},
            "job": {"id": str(job.id), "title": job.title} if job is not None else None,
            "better_version": better,
            "verdict": verdict_text,
            "hallucination_free": counts[HALLUCINATION] == 0,
            "counts": counts,
            "scores": scores,
            "changes": changes,
            "steps": steps,
        }

    @staticmethod
    def _decide(base: ResumeVersion, compare: ResumeVersion, counts: dict[str, int],
                scores: dict[str, Any] | None) -> tuple[str, str]:
        """Pick the better version. A version with invented content never wins on score alone."""
        older, newer = base.version_number, compare.version_number
        if counts[HALLUCINATION]:
            return "base", (f"Keep {older}. {newer} has {counts[HALLUCINATION]} line(s) the profile does not back up; "
                            f"fix or remove them before using it.")
        change = scores.get("change") if scores else None
        if change is not None:
            if change > 0:
                return "compare", f"{newer} is better: it shows {change} more points of what the job asks for, with no invented content."
            if change < 0:
                return "base", f"{older} is better: {newer} shows {abs(change)} points less of what the job asks for."
            if counts[LOST_KEYWORD]:
                return "base", f"Same score, but {newer} drops something the job asks for; keep {older}."
            return "either", f"Both versions show the same share of what the job asks for; {newer} is safe to use (no invented content)."
        if counts[LOST_KEYWORD] > counts[HELPS_MATCH]:
            return "base", f"{newer} removes more job keywords than it adds; keep {older}."
        return "compare", f"{newer} is safe to use: every new line is backed by the profile. Pick a job to compare scores."
