"""Turn resume text into a well-formatted PDF or Word file.

The text of a resume version (uploaded or produced by the agent) is first parsed into a simple
structure (name, contact lines, sections with entries and bullets) and then rendered with one of
two templates:

* ``classic`` - centred name, small-caps section headings with a rule under them.
* ``modern``  - left-aligned name in the accent colour, coloured section headings.

Both templates are one column and use real text (no images or tables for layout), so applicant
tracking systems can read them.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from app.services.text_cleanup import normalize_bullets

TEMPLATES = ("classic", "modern")

_KNOWN_SECTIONS = {
    "summary", "professional summary", "profile", "objective", "career objective", "about me",
    "skills", "technical skills", "core skills", "key skills", "skills and tools",
    "experience", "work experience", "professional experience", "employment", "internships", "internship",
    "projects", "academic projects", "personal projects", "key projects",
    "education", "certifications", "certificates", "courses", "achievements", "awards",
    "publications", "languages", "interests", "hobbies", "volunteering", "extracurricular activities",
    "positions of responsibility", "leadership", "activities", "references",
}
_BULLET = re.compile(r"^[•●▪\-\*–]\s*")
_CAPS_HEADING = re.compile(r"^[A-Z][A-Z0-9 &/,\-]{2,40}$")
# "Software Intern, Acme      Jun 2024 - Aug 2024" or "... | 2023 - Present"
_LABEL = re.compile(r"^([A-Za-z][A-Za-z &/+.\-]{1,28}):\s")
_PAREN_DATES = re.compile(r"^(?P<left>.*?\S)\s*\((?P<right>[^()]*\d{4}[^()]*)\)\s*$")
_PARAGRAPH_SECTIONS = {"summary", "professional summary", "profile", "objective", "career objective", "about me"}
_DATE_TAIL = re.compile(
    r"^(?P<left>.*?\S)\s*(?:\s{2,}|\s\|\s|\t)\s*(?P<right>(?:[A-Z][a-z]{2,8}\.?\s)?\d{4}.*|Present.*)$"
)


@dataclass
class Entry:
    """One line inside a section, with the bullets that follow it."""

    text: str
    right: str = ""          # dates or location shown on the right
    bullets: list[str] = field(default_factory=list)
    is_bullet_only: bool = False


@dataclass
class Section:
    title: str
    entries: list[Entry] = field(default_factory=list)


@dataclass
class ParsedResume:
    name: str = ""
    contact: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)


def _is_heading(line: str) -> bool:
    plain = line.strip().rstrip(":").strip()
    if not plain or len(plain) > 42:
        return False
    if plain.lower() in _KNOWN_SECTIONS:
        return True
    return bool(_CAPS_HEADING.fullmatch(plain)) and len(plain.split()) <= 5


def parse_resume_text(text: str) -> ParsedResume:
    """Split plain resume text into name, contact lines and sections."""
    lines = [ln.replace("​", "").strip() for ln in normalize_bullets(text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    parsed = ParsedResume()
    if not lines:
        return parsed

    idx = 0
    parsed.name = lines[0]
    idx = 1
    # contact block: lines before the first heading, at most 3
    while idx < len(lines) and not _is_heading(lines[idx]) and len(parsed.contact) < 3:
        parsed.contact.append(lines[idx])
        idx += 1

    current: Section | None = None
    for line in lines[idx:]:
        if _is_heading(line):
            current = Section(title=line.rstrip(":").strip())
            parsed.sections.append(current)
            continue
        if current is None:
            current = Section(title="")
            parsed.sections.append(current)
        if _BULLET.match(line):
            bullet = _BULLET.sub("", line).strip()
            if current.entries and not current.entries[-1].is_bullet_only:
                current.entries[-1].bullets.append(bullet)
            elif current.entries and current.entries[-1].is_bullet_only:
                current.entries[-1].bullets.append(bullet)
            else:
                current.entries.append(Entry(text="", bullets=[bullet], is_bullet_only=True))
            continue
        # wrapped text: a lowercase start, an unclosed "(" or a summary paragraph continues the last line
        last_text = current.entries[-1].bullets[-1] if current.entries and current.entries[-1].bullets else (
            current.entries[-1].text if current.entries else ""
        )
        continues = bool(current.entries) and (
            line[:1].islower()
            or last_text.count("(") > last_text.count(")")
            or last_text.endswith((",", "-", "&", " and", " with", " of", " in", " for", " to"))
            or (current.title.lower() in _PARAGRAPH_SECTIONS and not last_text.endswith((".", "!", "?")))
        )
        if continues:
            last = current.entries[-1]
            if last.bullets:
                last.bullets[-1] = f"{last.bullets[-1]} {line}"
            else:
                last.text = f"{last.text} {line}".strip()
            continue
        match = _DATE_TAIL.match(line) or _PAREN_DATES.match(line)
        if match:
            current.entries.append(Entry(text=match.group("left").strip(" |"), right=match.group("right").strip()))
        else:
            current.entries.append(Entry(text=line))
    return parsed


# --------------------------------------------------------------------------- PDF


def render_pdf(text: str, template: str = "classic") -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    parsed = parse_resume_text(text)
    modern = template == "modern"
    accent = colors.HexColor("#1D4ED8") if modern else colors.HexColor("#111827")
    muted = colors.HexColor("#4B5563")

    body = ParagraphStyle("body", fontName="Helvetica", fontSize=10.4, leading=14.2, textColor=colors.HexColor("#111827"))
    name_style = ParagraphStyle(
        "name", parent=body, fontName="Helvetica-Bold", fontSize=23, leading=27,
        alignment=TA_LEFT if modern else TA_CENTER, textColor=accent,
    )
    contact_style = ParagraphStyle(
        "contact", parent=body, fontSize=9.8, leading=13, alignment=TA_LEFT if modern else TA_CENTER, textColor=muted,
    )
    head_style = ParagraphStyle(
        "head", parent=body, fontName="Helvetica-Bold", fontSize=11.6, leading=14, spaceBefore=12,
        textColor=accent,
    )
    entry_style = ParagraphStyle("entry", parent=body, fontName="Helvetica-Bold")
    right_style = ParagraphStyle("right", parent=body, alignment=2, textColor=muted, fontSize=9.8)
    bullet_style = ParagraphStyle("bullet", parent=body, leftIndent=12, bulletIndent=2, spaceBefore=2)

    page_width = A4[0] - 36 * mm
    story: list = []
    if parsed.name:
        story.append(Paragraph(escape(parsed.name), name_style))
    if parsed.contact:
        story.append(Spacer(1, 2))
        story.append(Paragraph(" &nbsp;|&nbsp; ".join(escape(c) for c in parsed.contact), contact_style))
    story.append(Spacer(1, 6))

    for section in parsed.sections:
        block: list = []
        if section.title:
            title = section.title.upper() if not modern else section.title.title()
            block.append(Paragraph(escape(title), head_style))
            block.append(HRFlowable(width="100%", thickness=0.6 if not modern else 1.2,
                                    color=colors.HexColor("#9CA3AF") if not modern else accent, spaceBefore=2, spaceAfter=5))
        first = True
        for entry in section.entries:
            parts: list = []
            if entry.text:
                is_header_line = bool(entry.right) or bool(entry.bullets)
                style = entry_style if is_header_line else body
                if entry.right:
                    row = Table(
                        [[Paragraph(escape(entry.text), style), Paragraph(escape(entry.right), right_style)]],
                        colWidths=[page_width * 0.72, page_width * 0.28],
                    )
                    row.setStyle(TableStyle([
                        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                        ("TOPPADDING", (0, 0), (-1, -1), 1 if not first else 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]))
                    parts.append(row)
                else:
                    label = _LABEL.match(entry.text)
                    if label and style is body:
                        markup = f"<b>{escape(label.group(1))}:</b>{escape(entry.text[label.end(1) + 1:])}"
                    else:
                        markup = escape(entry.text)
                    parts.append(Paragraph(markup, style))
            for bullet in entry.bullets:
                parts.append(Paragraph(escape(bullet), bullet_style, bulletText="•"))
            if first and block:
                block.extend(parts)
                story.append(KeepTogether(block))
                block = []
            else:
                story.extend(parts)
            first = False
        if block:
            story.append(KeepTogether(block))

    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm, bottomMargin=15 * mm,
        title=parsed.name or "Resume", author=parsed.name or "",
    ).build(story or [Spacer(1, 1)])
    return buf.getvalue()


# --------------------------------------------------------------------------- DOCX


def render_docx(text: str, template: str = "classic") -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    parsed = parse_resume_text(text)
    modern = template == "modern"
    accent = RGBColor(0x1D, 0x4E, 0xD8) if modern else RGBColor(0x11, 0x18, 0x27)
    muted = RGBColor(0x4B, 0x55, 0x63)

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(18)
    section.top_margin = section.bottom_margin = Mm(15)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(1)
    normal.paragraph_format.space_before = Pt(0)
    text_width = section.page_width - section.left_margin - section.right_margin

    def rule_under(paragraph, color: str, size: str) -> None:
        p_pr = paragraph._p.get_or_add_pPr()
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for key, value in (("w:val", "single"), ("w:sz", size), ("w:space", "1"), ("w:color", color)):
            bottom.set(qn(key), value)
        border.append(bottom)
        p_pr.append(border)

    if parsed.name:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if modern else WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(parsed.name)
        run.bold = True
        run.font.size = Pt(20)
        run.font.color.rgb = accent
    if parsed.contact:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if modern else WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("  |  ".join(parsed.contact))
        run.font.size = Pt(9)
        run.font.color.rgb = muted

    for sec in parsed.sections:
        if sec.title:
            h = doc.add_paragraph()
            run = h.add_run(sec.title.upper() if not modern else sec.title.title())
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = accent
            h.paragraph_format.space_before = Pt(9)
            h.paragraph_format.space_after = Pt(3)
            h.paragraph_format.keep_with_next = True
            rule_under(h, "1D4ED8" if modern else "9CA3AF", "8" if modern else "6")
        for entry in sec.entries:
            if entry.text:
                p = doc.add_paragraph()
                bold = bool(entry.right) or bool(entry.bullets)
                label = _LABEL.match(entry.text)
                if label and not bold:
                    p.add_run(label.group(1) + ":").bold = True
                    p.add_run(entry.text[label.end(1) + 1:])
                else:
                    run = p.add_run(entry.text)
                    run.bold = bold
                if entry.right:
                    p.paragraph_format.tab_stops.add_tab_stop(text_width, WD_TAB_ALIGNMENT.RIGHT)
                    right = p.add_run("\t" + entry.right)
                    right.font.color.rgb = muted
                    right.font.size = Pt(9)
                if entry.bullets:
                    p.paragraph_format.keep_with_next = True
            for bullet in entry.bullets:
                b = doc.add_paragraph(style="List Bullet")
                b.paragraph_format.space_after = Pt(0)
                b.add_run(bullet)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_resume(text: str, fmt: str, template: str = "classic") -> tuple[bytes, str, str]:
    """Return (file bytes, media type, file extension)."""
    template = template if template in TEMPLATES else "classic"
    if fmt == "docx":
        return (
            render_docx(text, template),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "docx",
        )
    return render_pdf(text, template), "application/pdf", "pdf"
