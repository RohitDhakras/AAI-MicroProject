"""Tailoring must keep the student's own summary and skill groups (it used to flatten them)."""

from types import SimpleNamespace

from app.services.agent.resume_reader import read_resume
from app.services.diff_service import diff_service
from app.services.tailoring import FOCUS_LINE_PREFIX, _join_naturally, _strip_previous_focus_line

SAMPLE_RESUME_TEXT = """Aarav Mehta
PROFESSIONAL SUMMARY
Computer Engineering student building web applications using JavaScript, React and Node.js.
TECHNICAL SKILLS
Languages: JavaScript, Python
Frontend: React, HTML
Databases: MongoDB, MySQL
Tools: Git, Postman
"""


def test_skill_groups_are_read_and_kept_after_tailoring():
    snapshot = read_resume(SAMPLE_RESUME_TEXT)
    assert [group["label"] for group in snapshot["skill_groups"]] == ["Languages", "Frontend", "Databases", "Tools"]

    accepted = [
        SimpleNamespace(section="SKILLS", suggestion_type="REORDER", original_content="", proposed_content="MongoDB, React"),
        SimpleNamespace(section="SKILLS", suggestion_type="ADD_FROM_PROFILE", original_content=None, proposed_content="PostgreSQL"),
    ]
    rendered = diff_service.render_snapshot_to_text(diff_service.apply_accepted_suggestions(snapshot, accepted))

    assert "Languages: JavaScript, Python" in rendered
    assert "Databases: MongoDB, MySQL, PostgreSQL" in rendered  # new skill lands in the right group
    assert "Tools: Git, Postman" in rendered


def test_focus_line_is_added_once_and_reads_naturally():
    assert _join_naturally(["Express.js", "MongoDB", "Git"]) == "Express.js, MongoDB and Git"
    summary = f"Student building web apps. {FOCUS_LINE_PREFIX} Express.js and MongoDB."
    assert _strip_previous_focus_line(summary) == "Student building web apps."
