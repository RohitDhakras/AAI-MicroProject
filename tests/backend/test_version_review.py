"""Version Review agent: invented lines are caught, and they can never win on score alone."""

from types import SimpleNamespace

from app.services.truth_guard import truth_guard_service
from app.services.version_review import (
    HALLUCINATION,
    HELPS_MATCH,
    LOST_KEYWORD,
    NEEDS_REVIEW,
    SAFE_NEUTRAL,
    VersionReviewAgent,
    _flatten,
    _is_content_line,
)

OLDER_RESUME = """Aarav Mehta
SKILLS
JavaScript, React, Node.js, Express.js, MongoDB, Git
PROJECTS
Student Notes Sharing Platform
- Built a web app using React, Node.js, Express.js and MongoDB.
"""


def _counts(**overrides):
    counts = {HELPS_MATCH: 0, SAFE_NEUTRAL: 0, NEEDS_REVIEW: 0, HALLUCINATION: 0, LOST_KEYWORD: 0}
    counts.update(overrides)
    return counts


def test_invented_line_is_flagged_by_the_truth_guard():
    knowledge_base = truth_guard_service.build_candidate_knowledge_base(
        None, SimpleNamespace(extracted_text=OLDER_RESUME, structured_snapshot={})
    )
    invented = "Led a team of 10 engineers deploying Kubernetes on AWS, cutting costs by 40%."
    check = truth_guard_service.validate_suggestion("RESUME", "EMPHASIZE", None, invented, knowledge_base)
    unsupported = {s for claim in check.claims for s in claim.unsupported_skills}
    assert check.status == "UNSUPPORTED"
    assert {"Kubernetes", "AWS"} <= unsupported

    true_line = "Built a web app using React, Node.js, Express.js and MongoDB."
    assert truth_guard_service.validate_suggestion("RESUME", "EMPHASIZE", None, true_line, knowledge_base).status == "VERIFIED"


def test_a_version_with_invented_content_never_wins_even_with_a_higher_score():
    older, newer = SimpleNamespace(version_number="v1.1"), SimpleNamespace(version_number="v1.2")
    better, verdict = VersionReviewAgent._decide(older, newer, _counts(**{HALLUCINATION: 1, HELPS_MATCH: 3}), {"change": 25.0})
    assert better == "base" and "Keep v1.1" in verdict

    better, _ = VersionReviewAgent._decide(older, newer, _counts(**{HELPS_MATCH: 2}), {"change": 12.5})
    assert better == "compare"

    better, _ = VersionReviewAgent._decide(older, newer, _counts(), {"change": -3.0})
    assert better == "base"


def test_headings_and_reformatted_lines_are_not_counted_as_changes():
    assert not _is_content_line("TECHNICAL SKILLS")
    assert not _is_content_line("Projects")
    assert _is_content_line("• Built a REST API with Express.js")
    assert _flatten("• Built a web app using React,\n Node.js") in _flatten("- Built a web app using React, Node.js and more")


def test_new_version_number_continues_after_the_highest_existing_one():
    from app.services.resume_service import ResumeService

    existing = [SimpleNamespace(version_number=v) for v in ("v1.0", "v1.1", "v1.2", "v1.3", "v1.4")]
    # re-tailoring v1.2 must give v1.5, not a second v1.3
    assert ResumeService(None)._generate_next_version_number(existing) == "v1.5"


def test_tailoring_notes_name_the_projects_that_match_the_job():
    from app.api.v1.endpoints.tailoring import _clean_entry_name, _relevant_entries

    snapshot = {
        "projects": [
            {"title": "Student Notes Sharing Platform | Jan 2025", "bullets": ["Built it with React, Node.js and MongoDB."]},
            {"title": "Weather CLI", "bullets": ["A small Python script."]},
        ],
        "experience": [{"role": "Web Development Intern", "bullets": ["Built React components."]}],
    }
    entries = _relevant_entries(snapshot, {"react", "node.js", "mongodb"})
    assert entries[0]["name"] == "Student Notes Sharing Platform"
    assert entries[0]["job_skills_shown"] == ["mongodb", "node.js", "react"]
    assert all(entry["name"] != "Weather CLI" for entry in entries)
    assert _clean_entry_name("Project: Notes App") == "Notes App"


def test_education_requirement_matches_by_degree_and_field_not_wording():
    from app.services.matching_engine import _education_verdict

    requirement = "B.E. / B.Tech in Computer Engineering, IT or a related field (2026 or 2027 batch)."

    def verdict(degree_text):
        evidence = SimpleNamespace(entity_name=degree_text, text_content=degree_text)
        return _education_verdict(requirement, [(degree_text, evidence)])[0]

    assert verdict("B.E. in Computer Engineering from VESIT") == "MATCHED"
    assert verdict("Bachelor of Engineering in Information Technology") == "MATCHED"
    assert verdict("B.E. in Mechanical Engineering") == "PARTIAL"
    assert verdict("HSC in Science") == "MISSING"


def test_resume_coverage_moves_with_what_the_version_actually_says():
    requirements = [
        SimpleNamespace(text="Hands-on experience with React.js.", category="SKILL", importance="REQUIRED", extracted_skill="React"),
        SimpleNamespace(text="Working knowledge of MongoDB or another NoSQL database.", category="SKILL", importance="REQUIRED", extracted_skill="MongoDB"),
        SimpleNamespace(text="Experience with SQL databases such as PostgreSQL.", category="SKILL", importance="PREFERRED", extracted_skill="PostgreSQL"),
        SimpleNamespace(text="Good communication and a willingness to learn quickly.", category="OTHER", importance="REQUIRED", extracted_skill=None),
    ]
    job = SimpleNamespace(requirements=requirements)
    older = "Skills: React, MongoDB"
    newer = "Skills: React, MongoDB, PostgreSQL"
    weaker = "Skills: React"

    older_pct = VersionReviewAgent._resume_coverage(job, older)["percent"]
    newer_pct = VersionReviewAgent._resume_coverage(job, newer)["percent"]
    weaker_pct = VersionReviewAgent._resume_coverage(job, weaker)["percent"]
    assert weaker_pct < older_pct < newer_pct == 100.0  # the soft requirement is left out, not counted as missing
