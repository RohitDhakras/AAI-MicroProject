"""Tests for the formatted resume export (PDF and Word)."""

from app.services.resume_export import export_resume, parse_resume_text

SAMPLE = """Asha Rao
Software Engineer | asha@example.com | Mumbai
SUMMARY
Backend developer who builds APIs with Python and
FastAPI.
EXPERIENCE
Backend Intern, Acme Labs   Jun 2024 - Aug 2024
• Built REST endpoints with FastAPI and
tested them with pytest.
• Cut query time by caching results.
SKILLS
Languages: Python, SQL
"""


def test_parse_finds_name_contact_sections_and_dates():
    parsed = parse_resume_text(SAMPLE)
    assert parsed.name == "Asha Rao"
    assert parsed.contact == ["Software Engineer | asha@example.com | Mumbai"]
    titles = [s.title for s in parsed.sections]
    assert titles == ["SUMMARY", "EXPERIENCE", "SKILLS"]
    summary = parsed.sections[0].entries
    assert len(summary) == 1 and summary[0].text.endswith("FastAPI.")
    job = parsed.sections[1].entries[0]
    assert job.text == "Backend Intern, Acme Labs" and job.right == "Jun 2024 - Aug 2024"
    assert job.bullets[0].endswith("tested them with pytest.") and len(job.bullets) == 2


def test_export_produces_pdf_and_docx_for_both_templates():
    for template in ("classic", "modern"):
        pdf, media, ext = export_resume(SAMPLE, "pdf", template)
        assert pdf.startswith(b"%PDF") and media == "application/pdf" and ext == "pdf"
        docx, media, ext = export_resume(SAMPLE, "docx", template)
        assert docx[:2] == b"PK" and ext == "docx"
