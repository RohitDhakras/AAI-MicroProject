"""Bullets from PDF/Word resumes must come out as one '• ' line each."""

from app.services.text_cleanup import normalize_bullets


def test_pdf_bullet_on_its_own_line_joins_its_text():
    assert normalize_bullets("Project\n\x7f\nBuilt an app.\n\x7f\nAdded login.") == "Project\n• Built an app.\n• Added login."


def test_bullets_inside_a_paragraph_are_split():
    assert normalize_bullets("Built an app. \x7f Added login.  Wrote tests.") == "Built an app.\n• Added login.\n• Wrote tests."


def test_wrapped_bullet_is_joined_back():
    assert normalize_bullets("• Built a web app using React,\nNode.js and MongoDB.") == "• Built a web app using React, Node.js and MongoDB."


def test_separators_and_dates_are_left_alone():
    text = "a@b.com • +91 900 • Pune\nB.E. (2023 – 2027)"
    assert normalize_bullets(text) == text
