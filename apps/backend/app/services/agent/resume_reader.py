"""Rule-based reader that turns plain resume text into a structured snapshot.

ResumeForge's tailoring pipeline edits a *structured snapshot* of a resume
(summary, skills, experience, projects, education ...).  An uploaded PDF/DOCX
only has plain text, so without this reader the pipeline would rebuild the new
resume from the profile alone and lose most of the original content.

No LLM is used: headings are recognised by name and entries by bullets.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.text_cleanup import normalize_bullets

_BULLET = re.compile(r"^\s*[●•▪◦·\-\*]\s*")
_ZW = re.compile("[​‌‍﻿]")

_SECTION_NAMES = {
    "summary": {"SUMMARY", "PROFESSIONAL SUMMARY", "OBJECTIVE", "CAREER OBJECTIVE", "PROFILE", "ABOUT ME"},
    "skills": {"SKILLS", "TECHNICAL SKILLS", "KEY SKILLS", "CORE SKILLS", "TECHNOLOGIES"},
    "experience": {"EXPERIENCE", "WORK EXPERIENCE", "PROFESSIONAL EXPERIENCE", "INTERNSHIP", "INTERNSHIPS",
                   "INTERNSHIP EXPERIENCE", "EMPLOYMENT"},
    "projects": {"PROJECTS", "ACADEMIC PROJECTS", "PERSONAL PROJECTS", "KEY PROJECTS"},
    "education": {"EDUCATION", "ACADEMIC BACKGROUND", "QUALIFICATIONS"},
    "certifications": {"CERTIFICATIONS", "CERTIFICATES", "COURSES"},
    "achievements": {"ACHIEVEMENTS", "ACHIEVEMENTS & COMPETITIVE EXAMS", "AWARDS", "HONORS", "ACHIEVEMENTS AND AWARDS"},
}
_HEADING = re.compile(r"^[A-Z][A-Z &/,\-]{2,60}$")


def _clean(line: str) -> str:
    # wide gaps in PDF text separate a title from its date; keep them readable
    return re.sub(r"\s{3,}", " | ", _ZW.sub("", line).strip())


def _section_of(line: str) -> str | None:
    s = line.strip()
    if not _HEADING.match(s):
        return None
    for key, names in _SECTION_NAMES.items():
        if s in names:
            return key
    return "other:" + s.title()  # an unknown all-caps heading


def split_sections(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Return (header lines, [(section key, lines)])."""
    header: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for raw in (text or "").splitlines():
        line = _clean(raw)
        if not line.strip():
            continue
        key = _section_of(line)
        if key:
            current = []
            sections.append((key, current))
        elif current is None:
            header.append(line.strip())
        else:
            current.append(line)
    return header, sections


def _join_wrapped(lines: list[str]) -> list[str]:
    """Join a line that starts in lowercase onto the previous one (PDF line wrapping)."""
    out: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        if (
            out and stripped and not _BULLET.match(stripped)
            and (stripped[0].islower() or out[-1].endswith(("-", "\u2013", ",", "(")))
        ):
            out[-1] = out[-1] + " " + stripped
        else:
            out.append(stripped)
    return out


def _parse_skills(lines: list[str]) -> list[str]:
    skills: list[str] = []
    for ln in _join_wrapped(lines):
        body = ln.split(":", 1)[1] if ":" in ln else ln
        for part in re.split(r"[,;|]", body):
            name = _BULLET.sub("", part).strip(" .")
            if name and len(name) <= 40 and name.lower() not in {s.lower() for s in skills}:
                skills.append(name)
    return skills


def _parse_skill_groups(lines: list[str]) -> list[dict[str, Any]]:
    """Keep "Label: a, b, c" lines as labelled groups so a tailored resume keeps its structure."""
    groups: list[dict[str, Any]] = []
    for ln in _join_wrapped(lines):
        label, colon, body = ln.partition(":")
        label = _BULLET.sub("", label).strip()
        if not colon or not label or len(label) > 30:
            continue
        group_skills = [_BULLET.sub("", part).strip(" .") for part in re.split(r"[,;|]", body)]
        group_skills = [name for name in group_skills if name and len(name) <= 40]
        if group_skills:
            groups.append({"label": label, "skills": group_skills})
    return groups


def _parse_entries(lines: list[str], *, kind: str) -> list[dict[str, Any]]:
    """Entries start with a non-bullet line that follows a bullet (or the section start)."""
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    last_was_bullet = True
    for ln in _join_wrapped(lines):
        if not ln:
            continue
        if _BULLET.match(ln):
            if cur is None:
                cur = {"title": "", "description": "", "bullets": []}
                entries.append(cur)
            cur["bullets"].append(_BULLET.sub("", ln).strip())
            last_was_bullet = True
            continue
        if cur is not None and last_was_bullet and cur["bullets"] and not cur["bullets"][-1].endswith((".", "!", "?", ")", ":", "%")):
            cur["bullets"][-1] += " " + ln  # a bullet wrapped onto the next line
            continue
        if cur is None or last_was_bullet:
            cur = {"title": ln, "description": "", "bullets": []}
            entries.append(cur)
        else:
            cur["description"] = (cur["description"] + " " + ln).strip()
        last_was_bullet = False
    for e in entries:
        title = e["title"]
        if kind == "experience":
            role, _, company = title.partition(",")
            e["role"] = role.strip() or title
            e["company"] = company.strip()
        else:
            e["name"] = title
    return entries


def read_resume(text: str) -> dict[str, Any]:
    """Structured snapshot of a resume's text (keys match ResumeForge's snapshot)."""
    text = normalize_bullets(text)  # odd bullet glyphs from PDFs would otherwise break entries apart
    header, sections = split_sections(text)
    snap: dict[str, Any] = {
        "header": header,
        "summary": "",
        "skills": [],
        "experience": [],
        "projects": [],
        "education": [],
        "certifications": [],
        "achievements": [],
        "extra_sections": {},
    }
    for key, lines in sections:
        if key == "summary":
            snap["summary"] = " ".join(_join_wrapped(lines)).strip()
        elif key == "skills":
            snap["skills"].extend(s for s in _parse_skills(lines) if s not in snap["skills"])
            skill_groups = _parse_skill_groups(lines)
            if len(skill_groups) >= 2:
                snap.setdefault("skill_groups", []).extend(skill_groups)
        elif key == "experience":
            snap["experience"].extend(_parse_entries(lines, kind="experience"))
        elif key == "projects":
            for p in _parse_entries(lines, kind="project"):
                p["title"] = p["title"]
                snap["projects"].append(p)
        elif key in ("education", "certifications", "achievements"):
            snap[key].extend(_BULLET.sub("", x).strip() for x in _join_wrapped(lines) if x.strip())
        elif key.startswith("other:"):
            snap["extra_sections"][key[6:]] = [_BULLET.sub("", x).strip() for x in _join_wrapped(lines)]
    return snap
