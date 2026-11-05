"""Clean up text extracted from resume files.

PDF and Word files draw bullets with many different glyphs. pypdf often returns them as odd
characters (for example '\\x7f' or private-use symbols such as '\\uf0b7'), sometimes on a line of
their own and sometimes in the middle of a line. Left as they are, they show up as squares and
the bullet text runs into the paragraph. ``normalize_bullets`` turns every bullet into a line that
starts with '• '.
"""

from __future__ import annotations

import re

# Characters used only as bullet markers (never as normal text).
BULLET_GLYPHS = (
    "\x7f"      # what pypdf often returns for a bullet
    "•"    # •
    "●"    # ●
    "▪"    # ▪
    "■"    # ■
    "◦"    # ◦
    "‣"    # ‣
    "⁃"    # ⁃
    "∙"    # ∙
    "➢"    # ➢
    "►"    # ►
    "✓"    # ✓
    ""  # Symbol/Wingdings bullets from Word
)
_GLYPH_CLASS = "[" + re.escape(BULLET_GLYPHS) + "]"
_ONLY_GLYPH = re.compile(rf"^\s*{_GLYPH_CLASS}\s*$")
_LEADING_GLYPH = re.compile(rf"^\s*(?:{_GLYPH_CLASS}|[-*–](?=\s))\s*")
# '\x7f' and private-use glyphs are never separators, so they always start a new bullet.
# Visible ones (•, ●, ...) only do after the end of a sentence, so "Pune • India" stays as it is.
_INLINE_GLYPH = re.compile(rf"\s*[\x7f\uf0b7\uf0a7\uf0d8\uf076\uf0fc\uf0a8]\s*|(?<=[.!?;:)\]])\s+{_GLYPH_CLASS}\s+")


_CONTINUES = re.compile(r"(,|\b(and|or|with|of|for|to|in|using|the|a|an))$", re.IGNORECASE)


def normalize_bullets(text: str) -> str:
    """Put every bullet on its own line, starting with '• ', and re-join bullets that wrapped."""
    if not text:
        return text or ""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if _ONLY_GLYPH.match(raw):
            lines.append(raw)  # a bullet whose text is on the next line
        else:
            # a bullet in the middle of a line starts a new line
            lines.extend(part for part in _INLINE_GLYPH.sub("\n\u2022 ", raw).split("\n") if part.strip())
            if not raw.strip():
                lines.append("")
    out: list[str] = []
    pending_bullet = False
    for line in lines:
        if _ONLY_GLYPH.match(line):
            pending_bullet = True
            continue
        if not line.strip():
            if not pending_bullet and out and out[-1] != "":
                out.append("")
            continue
        if pending_bullet or _LEADING_GLYPH.match(line):
            out.append("\u2022 " + _LEADING_GLYPH.sub("", line).strip())
            pending_bullet = False
            continue
        prev = out[-1] if out else ""
        stripped = line.strip()
        # a bullet that wrapped onto the next line: join it back
        if prev.startswith("\u2022 ") and not prev.endswith((".", "!", "?")) and (
            _CONTINUES.search(prev) or stripped[:1].islower()
        ):
            out[-1] = prev + " " + stripped
        else:
            out.append(line.rstrip())
    return "\n".join(out).strip()
