"""Career Agent demo (Streamlit).

Talks to the ResumeForge FastAPI backend over HTTP only; it does not import
any backend code. Start with:  streamlit run app.py
"""

import io
import os
import re
import time

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="ResumeForge", page_icon="🧭", layout="wide")

st.markdown(
    """
    <style>
    button, [role="button"], [role="tab"], [role="option"], [data-baseweb="select"], [data-baseweb="select"] *,
    summary, label, select, input[type="checkbox"], input[type="radio"], [data-testid="stFileUploaderDropzone"],
    [data-testid="stFileUploaderDropzone"] *, [data-testid="stExpander"] summary, [data-testid="stSlider"] [role="slider"] {
        cursor: pointer !important;
    }
    button:disabled, [aria-disabled="true"], [aria-disabled="true"] * { cursor: not-allowed !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

DEFAULT_API = "http://localhost:8000/api/v1"
DEFAULT_TOOLS = [
    "parse_jd",
    "score_candidate_versions",
    "select_base_version",
    "ingest_resume",
    "tailor_resume",
    "apply_suggestions",
    "verify_match",
]
DEFAULT_FAULT_MODES = ["timeout", "error", "empty", "low_confidence", "unsupported_claim"]

# Where each component lives in the backend (for the review).
COMPONENTS = [
    ("Planner", "planner.py", "Builds the ordered, dependency-aware plan with a success criterion per step"),
    ("Executor", "executor.py", "Runs a step through the tool layer, applies injected faults, records the outcome"),
    ("Verifier", "verifier.py", "Checks the outcome against the step's success criteria"),
    ("Diagnoser", "diagnoser.py", "Finds the root cause of a failure (transient, evidence gap, wording gap, ...)"),
    ("AlternativeGenerator", "alternative_generator.py", "Proposes recovery options with trade-offs"),
    ("DecisionMaker", "decision_maker.py", "Chooses retry, reroute or escalate and records rejected options"),
    ("PlanReviser", "plan_reviser.py", "Changes only the affected steps and keeps completed work"),
    ("TrailLogger", "trail_logger.py", "Writes every event of the reasoning trail"),
    ("EscalationGuard", "escalation_guard.py", "Enforces authority limits and builds the escalation package"),
    ("Orchestrator", "orchestrator.py", "Runs the loop and calls every component through one gateway"),
]
BACKEND_DIR = "apps/backend/app/services/agent/"

EVENT_ICONS = {
    "PLAN_CREATED": "🗺️",
    "STEP_EXECUTED": "⚙️",
    "STEP_VERIFIED": "✅",
    "DIAGNOSIS": "🔎",
    "ALTERNATIVES": "🔀",
    "DECISION": "⚖️",
    "PLAN_REVISED": "✏️",
    "ESCALATION": "🚨",
    "HUMAN_RESPONSE": "🙋",
    "RUN_RESUMED": "▶️",
    "ERROR": "❌",
}
HIGHLIGHT = {"DIAGNOSIS", "ALTERNATIVES", "DECISION", "PLAN_REVISED", "ESCALATION", "ERROR"}
STATUS_COLOR = {
    "running": "blue",
    "awaiting_human": "orange",
    "succeeded": "green",
    "escalated": "orange",
    "failed": "red",
}


COLUMN_LABELS = {
    "version_number": "Version",
    "change_summary": "What changed",
    "years_of_experience": "Years of experience",
    "start_date": "Start date",
    "end_date": "End date",
    "text": "Requirement",
    "importance": "Importance",
}

# ---------------------------------------------------------------- helpers
def api(method: str, path: str, **kwargs):
    """Call the backend. Returns (ok, data_or_error_message)."""
    url = st.session_state.api_url.rstrip("/") + path
    try:
        resp = requests.request(method, url, timeout=kwargs.pop("timeout", 30), **kwargs)
    except requests.RequestException as exc:
        return False, f"Cannot reach the backend: {exc}"
    if resp.status_code >= 400:
        return False, f"{resp.status_code}: {resp.text[:300]}"
    try:
        return True, resp.json()
    except ValueError:
        return True, None


def as_list(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "data", "results"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def result_of(event: dict) -> dict:
    payload = event.get("payload") or {}
    res = payload.get("result", payload)
    return res if isinstance(res, dict) else {"value": res}


STEP_TEXT = {
    "parse_jd": "reading the job description",
    "score_candidate_versions": "scoring your resume versions against the job",
    "select_base_version": "picking the best resume version to start from",
    "ingest_resume": "reading your resume and adding its facts to your profile",
    "tailor_resume": "tailoring your resume to the job",
    "apply_suggestions": "applying the verified improvements",
    "verify_match": "checking the new match score",
}
ERROR_TEXT = {
    "injected_timeout": "it timed out",
    "injected_error": "it hit an error",
    "invalid_input": "something in the input was invalid",
    "execution_exception": "something went wrong unexpectedly",
    "tool_not_found": "the step could not be run",
    "tool_timeout": "it took too long and was stopped",
    "mcp_unavailable": "the tool server could not be reached",
    "mcp_refused": "the tool server refused the request",
}
CAUSE_SHORT = {
    "transient_tool_error": "a temporary problem",
    "unsupported_claim_blocked": "a suggestion was blocked because your profile does not support it",
    "empty_output": "the step returned nothing",
    "low_confidence_source": "the job description was read with low confidence",
    "weak_base_version": "the starting resume version was too weak",
    "evidence_gap": "your profile is missing evidence for some requirements",
    "target_unreachable": "the target score cannot be reached with what your profile supports",
    "wording_gap": "the wording does not yet match the job",
    "score_below_target": "the score is still below your target",
    "mcp_refused": "the tool server refused the request",
    "tool_timeout": "a step took too long",
}
ACTION_TEXT = {
    "retry": "try the step again",
    "drop_claim": "drop the unsupported claim and continue",
    "switch_base": "start from a different resume version",
    "re_tailor": "tailor the resume again",
    "substitute": "use a safer way of reading the job description",
    "reroute": "take a different route",
    "escalate": "ask you for help",
}


def humanize(ev: dict) -> str:
    """Turn a trail event into one plain-English sentence."""
    etype = ev.get("event_type", "")
    summary = ev.get("summary", "") or ""
    res = result_of(ev)

    def step_of(text: str) -> str:
        m = re.search(r"\b(parse_jd|score_candidate_versions|select_base_version|ingest_resume|tailor_resume|apply_suggestions|verify_match)\b", text)
        return STEP_TEXT.get(m.group(1), "a step") if m else "a step"

    if etype == "PLAN_CREATED":
        m = re.search(r"(\d+) steps", summary)
        return f"Made a plan{' with ' + m.group(1) + ' steps' if m else ''}."
    if etype == "STEP_EXECUTED":
        what = step_of(summary).capitalize()
        if res.get("ok"):
            return f"{what}: done."
        why = ERROR_TEXT.get(res.get("error_code"), "it did not work")
        return f"{what}: failed because {why}."
    if etype == "STEP_VERIFIED":
        what = step_of(summary).capitalize()
        status = str(res.get("status", "")).lower()
        if status in ("passed", "pass", "ok", "success", "met", "achieved"):
            return f"{what}: checked, looks good."
        return f"{what}: checked, not good enough yet."
    if etype == "DIAGNOSIS":
        return f"Found the problem while {step_of(summary)}: {CAUSE_SHORT.get(res.get('cause'), 'unknown reason')}."
    if etype == "ALTERNATIVES":
        acts = [a.get("action") for a in (res.get("alternatives") or []) if isinstance(a, dict)]
        names = [ACTION_TEXT.get(a, str(a)) for a in acts]
        return "Options considered: " + ("; ".join(names) if names else "none") + "."
    if etype == "DECISION":
        return f"Decided to {ACTION_TEXT.get(res.get('action'), str(res.get('action')))}."
    if etype == "PLAN_REVISED":
        return "Updated the plan, keeping the work already done."
    if etype == "ESCALATION":
        return "Stopped and asked you for help."
    if etype == "HUMAN_RESPONSE":
        act = (ev.get("payload") or {}).get("action")
        return {"evidence_added": "You added evidence.", "accept_gap": "You accepted the best result.",
                "abort": "You stopped the run."}.get(act, "You answered.")
    if etype == "RUN_RESUMED":
        return "Continued the run, keeping the finished steps."
    if etype == "ERROR":
        return "Something went wrong inside the agent."
    return summary


# ---- bullet clean-up (same rules as the backend's services/text_cleanup.py) ----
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


def build_docx(text: str) -> bytes:
    """Render resume text as a compact, formatted Word document."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Inches, Pt

    doc = Document()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Inches(0.7)
    sec.top_margin = sec.bottom_margin = Inches(0.6)
    base = doc.styles["Normal"]
    base.font.name = "Calibri"
    base.font.size = Pt(10)
    base.paragraph_format.space_after = Pt(1)
    base.paragraph_format.space_before = Pt(0)
    width = sec.page_width - sec.left_margin - sec.right_margin

    bullet_re = re.compile(r"^[\u25cf\u2022\-\*]\s*")
    head_re = re.compile(r"[A-Z][A-Z &/,\-]{3,}")
    # 1) clean + join wrapped lines (a line starting lowercase continues the previous one)
    items: list[str] = []
    for raw in normalize_bullets(text or "").splitlines():
        ln = raw.replace("\u200b", "").strip()
        if not ln:
            continue
        if len(items) >= 3 and ln[0].islower() and not head_re.fullmatch(items[-1]):  # never merge the name/contact lines
            items[-1] = items[-1] + " " + ln
        else:
            items.append(ln)

    def add_with_tab(par, ln):
        m = re.match(r"^(.*?\S)\s{3,}(\S.*)$", ln)
        if m:
            par.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
            par.add_run(m.group(1))
            par.add_run("\t" + m.group(2))
        else:
            par.add_run(ln)
        return par

    for i, ln in enumerate(items):
        if i == 0:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(ln)
            r.bold = True
            r.font.size = Pt(18)
        elif i <= 2 and not head_re.fullmatch(ln):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run(ln)
        elif head_re.fullmatch(ln):
            h = doc.add_paragraph()
            r = h.add_run(ln)
            r.bold = True
            r.font.size = Pt(11.5)
            h.paragraph_format.space_before = Pt(8)
            h.paragraph_format.space_after = Pt(2)
            h.paragraph_format.keep_with_next = True
            # bottom border under section headings
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn
            pPr = h._p.get_or_add_pPr()
            bdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "808080")):
                bottom.set(qn(k), v)
            bdr.append(bottom)
            pPr.append(bdr)
        elif bullet_re.match(ln):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(0)
            p.add_run(bullet_re.sub("", ln))
        else:
            p = doc.add_paragraph()
            add_with_tab(p, ln)
            if re.search(r"\s{3,}\S", ln):
                for run in p.runs[:1]:
                    run.bold = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_pdf(text: str) -> bytes:
    """Render resume text as a compact one-column PDF."""
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer

    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=12)
    name_st = ParagraphStyle("n", parent=base, fontName="Helvetica-Bold", fontSize=17, leading=21, alignment=TA_CENTER)
    ctr = ParagraphStyle("c", parent=base, alignment=TA_CENTER)
    head_st = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=7)
    bul = ParagraphStyle("bl", parent=base, leftIndent=14, bulletIndent=4)
    bold = ParagraphStyle("bo", parent=base, fontName="Helvetica-Bold")

    bullet_re = re.compile(r"^[\u25cf\u2022\-\*]\s*")
    head_re = re.compile(r"[A-Z][A-Z &/,\-]{3,}")
    items: list[str] = []
    for raw in normalize_bullets(text or "").splitlines():
        ln = raw.replace("\u200b", "").strip()
        if not ln:
            continue
        if len(items) >= 3 and ln[0].islower() and not head_re.fullmatch(items[-1]):  # never merge the name/contact lines
            items[-1] = items[-1] + " " + ln
        else:
            items.append(ln)

    story: list = []
    for i, ln in enumerate(items):
        t = escape(ln)
        if i == 0:
            story.append(Paragraph(t, name_st))
        elif i <= 2 and not head_re.fullmatch(ln):
            story.append(Paragraph(t, ctr))
        elif head_re.fullmatch(ln):
            story.append(KeepTogether([Paragraph(t, head_st), HRFlowable(width="100%", thickness=0.6, color=colors.grey, spaceAfter=3)]))
        elif bullet_re.match(ln):
            story.append(Paragraph(escape(bullet_re.sub("", ln)), bul, bulletText="\u2022"))
        elif re.search(r"\s{3,}\S", ln):
            story.append(Paragraph(re.sub(r"\s{3,}", " &nbsp;|&nbsp; ", t), bold))
        else:
            story.append(Paragraph(t, base))
    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=0.7 * inch, rightMargin=0.7 * inch, topMargin=0.6 * inch, bottomMargin=0.6 * inch
    ).build(story or [Spacer(1, 1)])
    return buf.getvalue()


def is_simulated(ev: dict) -> bool:
    """True only when the event really came from an injected (simulated) failure."""
    res = result_of(ev)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return bool(res.get("simulated") or data.get("simulated_fault"))


def extract_file_text(name: str, data: bytes) -> str:
    """Read text out of an uploaded PDF or Word file (done here, in the demo UI)."""
    if name.lower().endswith(".pdf"):
        import pypdf

        reader = pypdf.PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
    import docx

    return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs).strip()


def guess_job_fields(text: str) -> dict:
    """Best-effort title / company / location from the top of a job description."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out = {"title": "", "company": "", "location": ""}
    if lines:
        out["title"] = lines[0][:120]
    for ln in lines[1:4]:
        if "|" in ln:
            parts = [p.strip() for p in ln.split("|")]
            out["company"] = parts[0]
            if len(parts) > 1:
                out["location"] = parts[1]
            break
    return out


def nonce(name: str) -> int:
    """Changing this number gives a form's inputs new keys, which empties them."""
    return st.session_state.get(f"nonce_{name}", 0)


def clear_form(name: str) -> None:
    st.session_state[f"nonce_{name}"] = nonce(name) + 1


def short(value, n=8):
    return str(value)[:n] if value else "-"


# ---------------------------------------------------------------- state
st.session_state.setdefault("api_url", DEFAULT_API)
st.session_state.setdefault("run_id", None)

ok, cfg = api("GET", "/agent/config")
cfg = cfg if ok and isinstance(cfg, dict) else {}
if not ok:
    st.error("Cannot reach the service right now. Please make sure it is running.")
fault_enabled = bool(cfg.get("fault_injection_enabled"))
auto_refresh = True

# Which screens to show:
#   APP_MODE=agent     (default) Career Agent, Jobs, Resumes, Profile
#   APP_MODE=scheduler Application Scheduler, Jobs, Resumes
#   APP_MODE=all       everything
APP_MODE = os.environ.get("APP_MODE", "all" if os.environ.get("SHOW_AGENT_TAB") == "1" else "agent").lower()
SHOW_AGENT_TAB = APP_MODE in ("agent", "all")
SHOW_SCHEDULER_TAB = APP_MODE in ("scheduler", "all")
_labels = (["🧭 Career Agent"] if SHOW_AGENT_TAB else []) + (["🖧 Application Scheduler"] if SHOW_SCHEDULER_TAB else []) \
    + ["💼 Jobs", "📄 Resumes"] + (["👤 Profile"] if SHOW_AGENT_TAB else [])
_tabs = dict(zip(_labels, st.tabs(_labels)))
tab_agent = _tabs.get("🧭 Career Agent")
tab_cluster = _tabs.get("🖧 Application Scheduler")
tab_jobs, tab_resumes = _tabs["💼 Jobs"], _tabs["📄 Resumes"]
tab_profile = _tabs.get("👤 Profile")

if SHOW_AGENT_TAB:  # the career-agent view; hidden by default so this app presents only the scheduler
    with tab_agent:
        # ---------------------------------------------------------------- start a run
        st.header("Prepare an application")
        st.caption(
            "Goal: reach the target match score for a job using the best resume version, "
            "with truthful changes only. The agent plans, acts, checks, diagnoses and replans."
        )

        ok_jobs, jobs_data = api("GET", "/jobs")
        jobs = as_list(jobs_data) if ok_jobs else []
        ok_res, res_data = api("GET", "/resumes")
        resumes = as_list(res_data) if ok_res else []

        version_options = {"Let the agent choose": None}
        for resume in resumes:
            for ver in resume.get("versions") or []:
                label = f"{resume.get('title', 'Resume')} · {ver.get('version_number', '?')} ({short(ver.get('id'))})"
                version_options[label] = ver.get("id")

        c1, c2 = st.columns(2)
        with c1:
            if jobs:
                job_labels = {f"{j.get('title', 'Job')} ({short(j.get('id'))})": j.get("id") for j in jobs}
                pick_job = st.selectbox("Job", list(job_labels), index=None, placeholder="Select a job")
                job_id = job_labels.get(pick_job)
            else:
                job_id = st.text_input("Job ID", help="Jobs could not be listed; paste a job ID.")
            base_label = st.selectbox("Base resume version", list(version_options), index=None, placeholder="Select a version (or let the agent choose)") or "Let the agent choose"
        with c2:
            target = st.slider("Target match score (0-100)", 0, 100, 80)

        # Optional demo switch, kept apart from the required inputs above.
        fault = None
        if fault_enabled:
            with st.expander("🧪 Simulate a failure (optional)"):
                inject = st.checkbox("Inject a failure into this run")
                f1, f2, f3 = st.columns(3)
                tool = f1.selectbox("Tool", cfg.get("tools") or DEFAULT_TOOLS, disabled=not inject)
                mode = f2.selectbox("Mode", cfg.get("fault_modes") or DEFAULT_FAULT_MODES, disabled=not inject)
                attempts = f3.number_input("Attempts affected", 1, 5, 1, disabled=not inject)
                if inject:
                    fault = {"tool": tool, "mode": mode, "affected_attempts": int(attempts)}
        active_run = False
        if st.session_state.get("run_id"):
            ok_a, cur = api("GET", f"/agent/runs/{st.session_state.run_id}")
            active_run = bool(ok_a and isinstance(cur, dict) and cur.get("status") == "running")
        submitted = st.button(
            "⏳ Agent is running..." if active_run else "Start agent run", type="primary", disabled=active_run,
        )
        if submitted and not job_id:
            st.warning("Please select a job first.")
            submitted = False

        if submitted:
            body = {"job_id": job_id, "target_score_pct": target}
            if version_options[base_label]:
                body["base_resume_version_id"] = version_options[base_label]
            if fault:
                body["fault_injection"] = fault
            ok, data = api("POST", "/agent/runs", json=body)
            if ok and isinstance(data, dict) and data.get("id"):
                st.session_state.run_id = data["id"]
                st.session_state[f"seen_{data['id']}"] = 0
                st.session_state["scroll_trail"] = True
                st.rerun()
            else:
                st.error(f"Could not start the run: {data}")

        # ---------------------------------------------------------------- pick a run
        ok_runs, runs_data = api("GET", "/agent/runs")
        runs = as_list(runs_data) if ok_runs else []
        if runs:
            labels = {
                f"{str(r.get('created_at', ''))[:19]} · {r.get('status')} · {short(r.get('id'))}": r.get("id")
                for r in runs
            }
            ids = list(labels.values())
            index = ids.index(st.session_state.run_id) if st.session_state.run_id in ids else None
            chosen = st.selectbox("Run", list(labels), index=index, placeholder="Select a past run")
            if chosen:
                st.session_state.run_id = labels[chosen]


        # ---------------------------------------------------------------- helpers for clicks
        def respond_done(ok_p, out) -> None:
            """After answering the agent: jump to the live progress and refresh at once."""
            if ok_p:
                st.session_state["scroll_trail"] = True
                st.rerun()
            else:
                st.toast(f"Could not send: {out}", icon="⚠️")

        PULSE_CSS = (
            "<style>@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}"
            ".pulse{animation:pulse 1.2s ease-in-out infinite;font-style:italic}</style>"
        )

        def scroll_to_bottom() -> None:
            script = """<script>
            const go = () => {
              const doc = window.parent.document;
              const m = doc.querySelector('[data-testid="stMain"]') || doc.querySelector('section.main');
              if (m) m.scrollTo({top: m.scrollHeight, behavior: 'smooth'});
            };
            setTimeout(go, 150); setTimeout(go, 700);
            </script>"""
            if hasattr(st, "iframe"):
                st.iframe(script, height=1)
            else:  # older Streamlit versions
                components.html(script, height=0)

        # ---------------------------------------------------------------- escalation card
        def last_error_text(events: list) -> str:
            for ev in reversed(events):
                if ev.get("event_type") == "STEP_EXECUTED":
                    res = result_of(ev)
                    if not res.get("ok"):
                        data = res.get("data") or {}
                        msg = str(data.get("error") or res.get("error_code") or "").strip()[:200]
                        import re as _re
                        frames = _re.findall(r'File "([^"]*app[\\/][^"]+)", line (\d+), in (\w+)', str(data.get("traceback") or ""))
                        where = ""
                        if frames:
                            f, ln, fn = frames[-1]
                            where = f" [in {f.replace(chr(92), '/').split('app/')[-1]}:{ln} {fn}]"
                        step = ev.get("payload", {}).get("tool") or ev.get("payload", {}).get("step_id") or ""
                        return (f"({step}) " if step else "") + msg + where
            return ""

        def base_resume_text(run: dict) -> str:
            arts = (run.get("result_data") or {}).get("artifacts") or {}
            base_id = arts.get("base_version_id")
            ok_r, res = api("GET", "/resumes")
            for r in as_list(res) if ok_r else []:
                for v in r.get("versions") or []:
                    if str(v.get("id")) == str(base_id):
                        return v.get("extracted_text") or ""
            return ""

        CAUSE_TEXT = {
            "evidence_gap": "Some requirements in this job have nothing in your profile to back them up.",
            "target_unreachable": "Everything the agent can truthfully do is already applied, but the score is still under your target.",
            "wording_gap": "Your profile has the experience, but the resume wording still does not match the job.",
            "score_below_target": "The score is still under your target.",
            "weak_base_version": "Your resume is too far from this job for the agent to build on it honestly.",
            "transient_tool_error": "A step kept failing with an unexpected error, even after the agent retried it.",
        }

        def render_escalation(run_id: str, pending: dict, run: dict, events: list) -> None:
            target = pending.get("target_score_pct")
            closest = pending.get("closest_score_pct")
            gaps = pending.get("gaps") or []
            with st.container(border=True):
                st.markdown("### 🚨 The agent needs your help")
                if closest is not None and target is not None:
                    st.markdown(
                        f"Your best match score is **{closest}%** and your target is **{target}%** "
                        f"(**{round(float(target) - float(closest), 1)} points short**). "
                        "The agent will not invent skills to close the gap."
                    )
                reason = str(pending.get("reason") or "")
                fallback = (
                    "The agent stopped because: " + reason.split(":", 1)[-1].strip() + "."
                    if reason else "The agent has reached the limit of what it may do alone."
                )
                st.write(CAUSE_TEXT.get(pending.get("cause"), fallback))
                if pending.get("cause") == "transient_tool_error":
                    err = last_error_text(events)
                    if err:
                        st.caption(f"Last error: {err}")

                resume_text = base_resume_text(run).lower()
                if gaps:
                    st.markdown("**What the job asks for that your profile does not show:**")
                    st.caption(
                        "The agent already read your resume, and these are not in it or in your profile. If you really have one, "
                        "add it here (with how long you have used it) or in the 👤 Profile tab, then click \"I added evidence - try again\"."
                    )
                    for gi, g in enumerate(gaps):
                        is_skill = len(g) <= 30
                        in_resume = is_skill and g.lower() in resume_text
                        c1, c2, c3 = st.columns([3, 2, 1])
                        c1.markdown(f"❌ **{g}**" + ("  \n📄 _mentioned in your resume_" if in_resume else ""))
                        if is_skill:
                            yrs = c2.number_input(
                                "Years", min_value=0.0, step=0.5, value=None, placeholder="Years (optional)",
                                key=f"gap_yrs_{run_id}_{gi}_{nonce('ev')}", label_visibility="collapsed",
                            )
                            if c3.button("Add", key=f"gap_add_{run_id}_{gi}_{nonce('ev')}"):
                                body = {"name": g, "category": "TECHNICAL"}
                                if yrs:
                                    body["years_of_experience"] = float(yrs)
                                ok_s, out = api("POST", "/profile/skills", json=body)
                                st.toast(f"Added {g} to your profile" if ok_s else f"Could not add: {out}", icon="✅" if ok_s else "⚠️")
                                if ok_s:
                                    clear_form("ev")
                                    st.rerun()
                        else:
                            c2.caption("Add it as experience or a project in the 👤 Profile tab.")
                else:
                    st.markdown(
                        f"**No single missing skill to add.** Every requirement the agent could check is already covered "
                        f"as far as your resume and profile show, so it scored only **{closest}%**. "
                        "To raise it, add more real skills, projects or experience in the 👤 Profile tab and try again - "
                        "or accept the best result below."
                        if closest is not None else
                        "**No single missing skill to add.** Add more real skills, projects or experience in the 👤 Profile tab, or accept the best result below."
                    )

                with st.expander("➕ Add a different skill"):
                    e1, e2, e3 = st.columns([3, 2, 2])
                    val = e1.text_input("Skill", key=f"ev_skill_{run_id}_{nonce('ev')}", placeholder="e.g. Kubernetes")
                    lvl = e2.selectbox(
                        "Level", ["beginner", "intermediate", "advanced", "expert"],
                        key=f"ev_lvl_{run_id}_{nonce('ev')}", index=None, placeholder="Level (optional)",
                    )
                    yrs2 = e3.number_input("Years of experience", min_value=0.0, step=0.5, value=None,
                                           key=f"ev_yrs_{run_id}_{nonce('ev')}")
                    if st.button("Add skill", key=f"ev_add_{run_id}_{nonce('ev')}"):
                        if val.strip():
                            body = {"name": val.strip(), "category": "TECHNICAL"}
                            if lvl:
                                body["proficiency"] = lvl
                            if yrs2:
                                body["years_of_experience"] = float(yrs2)
                            ok_s, out = api("POST", "/profile/skills", json=body)
                            st.toast(f"Added {val.strip()} to your profile" if ok_s else f"Could not add: {out}", icon="✅" if ok_s else "⚠️")
                            if ok_s:
                                clear_form("ev")
                                st.rerun()
                        else:
                            st.toast("Type a skill first.", icon="⚠️")

                st.markdown("**When you are done adding evidence:**")
                b1, b2, b3 = st.columns(3)
                if b1.button("🔁 I added evidence - try again", type="primary", key=f"respond_evidence_{run_id}"):
                    ok_p, out = api("POST", f"/agent/runs/{run_id}/respond", json={"action": "evidence_added"})
                    respond_done(ok_p, out)
                if b2.button("✅ Accept best result", key=f"respond_accept_{run_id}"):
                    ok_p, out = api("POST", f"/agent/runs/{run_id}/respond", json={"action": "accept_gap"})
                    respond_done(ok_p, out)
                if b3.button("🛑 Abort", key=f"respond_abort_{run_id}"):
                    ok_p, out = api("POST", f"/agent/runs/{run_id}/respond", json={"action": "abort"})
                    respond_done(ok_p, out)

        # ---------------------------------------------------------------- technical view (review only)
        def render_technical(run: dict, events: list) -> None:
            tab_plan, tab_calls, tab_decisions, tab_components = st.tabs(["Plan", "Tool calls (MCP)", "Decisions", "Components"])

            with tab_calls:
                calls = []
                for ev in events:
                    if ev.get("event_type") != "STEP_EXECUTED":
                        continue
                    summ = ev.get("summary", "")
                    m = re.search(r"Executed (\w+) \(attempt (\d+)\)", summ)
                    res = result_of(ev)
                    calls.append({
                        "Tool": m.group(1) if m else "-",
                        "Attempt": int(m.group(2)) if m else None,
                        "Result": "ok" if res.get("ok") else (res.get("error_code") or "failed"),
                        "Called through": "MCP server" if "via MCP" in summ else ("simulated fault" if "[simulated]" in summ else "direct"),
                    })
                if calls:
                    st.dataframe(pd.DataFrame(calls), hide_index=True)
                else:
                    st.info("No tool calls yet.")

            with tab_plan:
                plan = run.get("plan")
                steps = plan.get("steps", []) if isinstance(plan, dict) else (plan or [])
                if steps:
                    df = pd.DataFrame(steps)
                    cols = [c for c in ("key", "tool", "status", "attempt_count", "plan_revision", "depends_on") if c in df]
                    df = df[cols] if cols else df
                    st.dataframe(df, hide_index=True)
                    st.caption("Superseded steps were replaced by a plan revision; completed steps are kept, not re-run.")
                else:
                    st.info("The plan has not been saved yet.")

            with tab_decisions:
                decisions = [e for e in events if e.get("event_type") == "DECISION"]
                if not decisions:
                    st.info("No roadblocks so far: nothing to decide.")
                for ev in decisions:
                    before = [e for e in events if e.get("seq", 0) < ev.get("seq", 0)]
                    diag = next((e for e in reversed(before) if e.get("event_type") == "DIAGNOSIS"), None)
                    alts = next((e for e in reversed(before) if e.get("event_type") == "ALTERNATIVES"), None)
                    dec = result_of(ev)
                    with st.container(border=True):
                        st.markdown(f"**Decision: {dec.get('action', '?')}**")
                        if diag:
                            d = result_of(diag)
                            st.markdown(f"Why it failed: {d.get('cause', '?')} - {d.get('detail', '')}")
                        st.markdown(f"Reason: {dec.get('reason', '')}")
                        alt_list = (result_of(alts).get("alternatives") if alts else None) or []
                        if alt_list:
                            st.markdown("Considered:")
                            for a in alt_list:
                                if isinstance(a, dict):
                                    st.markdown(f"- {a.get('action')}: {a.get('description', '')}")
                        for r in dec.get("rejected") or []:
                            if isinstance(r, dict):
                                st.markdown(f"- Rejected {r.get('action')}: {r.get('reason')}")

            with tab_components:
                st.caption("Where each component runs in the backend, and what it did in this run.")
                counts: dict = {}
                for ev in events:
                    counts[ev.get("agent_name")] = counts.get(ev.get("agent_name"), 0) + 1
                rows = [
                    {"Component": n, "File": BACKEND_DIR + f, "Responsibility": role, "Events": counts.get(n, 0)}
                    for n, f, role in COMPONENTS
                ]
                st.dataframe(pd.DataFrame(rows), hide_index=True)

        # ---------------------------------------------------------------- tailored resume
        def render_result(run: dict, draft: bool = False) -> None:
            arts = (run.get("result_data") or {}).get("artifacts") or {}
            new_id = run.get("applied_resume_version_id") or arts.get("current_version_id")
            base_id = arts.get("base_version_id")
            if not new_id and not base_id:
                st.info("No resume was produced in this run.")
                return
            ok_r, res = api("GET", "/resumes")
            versions = {}
            for r in as_list(res) if ok_r else []:
                for v in r.get("versions") or []:
                    versions[str(v.get("id"))] = v
            new_v, base_v = versions.get(str(new_id)), versions.get(str(base_id))
            if not new_v:
                if not base_v:
                    st.info("No resume was produced in this run.")
                    return
                st.info(
                    "The agent could not add anything truthfully, so no new version was created. "
                    "Here is your starting resume, unchanged."
                )
                new_v, base_v, new_id = base_v, None, base_id
            job_title = ""
            ok_j, jb = api("GET", f"/jobs/{(run.get('input_data') or {}).get('job_id')}")
            if ok_j and isinstance(jb, dict):
                job_title = " ".join(x for x in (jb.get("title"), jb.get("company")) if x)
            st.markdown(("#### 📄 Best version so far" if draft else "#### 📄 Your tailored resume") + (f" for {job_title}" if job_title else ""))
            new_text = normalize_bullets(new_v.get("extracted_text") or "")
            old_text = (base_v or {}).get("extracted_text") or ""
            if base_v:
                def _norm(t: str) -> str:
                    return re.sub(r"[^a-z0-9+#.]+", " ", t.lower()).strip()

                base_blob = " " + _norm(old_text) + " "
                new_skills: list[str] = []
                new_points: list[str] = []
                for ln in new_text.splitlines():
                    raw = ln.strip().lstrip("\u2022-* ").strip()
                    if len(raw) < 3 or re.fullmatch(r"[A-Z][A-Z &/,\-]{3,}", raw):
                        continue
                    if " " + _norm(raw) + " " in base_blob:
                        continue
                    if raw.count(",") >= 3 and len(raw) < 400:  # a skills line: list only the new skills
                        for sk in [x.strip() for x in raw.split(",")]:
                            if sk and " " + _norm(sk) + " " not in base_blob and sk not in new_skills:
                                new_skills.append(sk)
                    else:
                        if raw not in new_points:
                            new_points.append(raw)
                if new_skills or new_points:
                    st.markdown("**What the agent added:**")
                    if new_skills:
                        st.markdown("🟢 **Skills:** " + ", ".join(new_skills))
                    for line in new_points[:8]:
                        st.markdown(f"🟢 {line}")
                    if len(new_points) > 8:
                        st.caption(f"...and {len(new_points) - 8} more points")
                else:
                    st.caption("No new content was needed - your resume already covered the job.")
            with st.expander("Read the full tailored resume"):
                st.text(new_text or "(no text)")
            fname = re.sub(r"[^A-Za-z0-9]+", "_", job_title or "tailored").strip("_")
            saved_in = ""
            for r in as_list(res) if ok_r else []:
                for v in r.get("versions") or []:
                    if str(v.get("id")) == str(new_id):
                        saved_in = f"**{r.get('title')}**, version {v.get('version_number')}"
            if saved_in and base_v:
                st.success(f"Saved to your 📄 Resumes tab as {saved_in}.")
            d1, d2 = st.columns(2)
            try:
                d1.download_button(
                    "⬇️ Download as Word (.docx)",
                    data=build_docx(new_text),
                    file_name=f"Resume_{fname}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                    key=f"dl_{new_id}",
                )
            except Exception:  # noqa: BLE001
                d1.caption("Word download is unavailable (python-docx is not installed).")
            try:
                try:
                    import reportlab  # noqa: F401
                except ImportError:
                    import subprocess
                    import sys

                    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "reportlab"], check=False, timeout=120)
                d2.download_button(
                    "⬇️ Download as PDF",
                    data=build_pdf(new_text),
                    file_name=f"Resume_{fname}.pdf",
                    mime="application/pdf",
                    key=f"dlpdf_{new_id}",
                )
            except Exception:  # noqa: BLE001
                d2.caption("PDF needs the reportlab package. Run: pip install reportlab, then restart the app.")


        # ---------------------------------------------------------------- run view
        def render_summary(run: dict, events: list, title: str) -> None:
            """Organised overview: key numbers on top, then a small table of what happened."""
            arts = (run.get("result_data") or {}).get("artifacts") or {}
            last: dict = {}
            for ev in events:
                if ev.get("event_type") != "STEP_EXECUTED":
                    continue
                m = re.search(r"Executed (\w+)", ev.get("summary", ""))
                res = result_of(ev)
                if m and res.get("ok"):
                    last[m.group(1)] = res.get("data") or {}
            scores = arts.get("version_scores") or {}
            labels = arts.get("version_labels") or {}
            base_id = arts.get("base_version_id")
            start = scores.get(base_id) if base_id else None
            v = last.get("verify_match") or {}
            final = v.get("match_score")
            best = final if final is not None else (run.get("best_score_pct") or start)
            tgt = run.get("target_score_pct")
            fmt = lambda x: f"{round(float(x), 1)}%" if x is not None else "-"  # noqa: E731
            with st.container(border=True):
                st.markdown(f"### {title}")
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Requirements found", arts.get("requirement_count") or "-")
                c2.metric("Starting score", fmt(start))
                c3.metric("Best score", fmt(best), delta=(f"{round(float(best) - float(start), 1)} pts" if best is not None and start is not None else None))
                c4.metric("Your target", fmt(tgt))
                rows = []
                if base_id:
                    rows.append(("Resume used", labels.get(base_id, short(base_id))))
                ing = last.get("ingest_resume")
                if ing is not None:
                    added = [f"{len(ing[k])} {n}" for k, n in (("skills_added", "skills"), ("projects_added", "projects"), ("experience_added", "experience entries")) if ing.get(k)]
                    rows.append(("Added to your profile", ", ".join(added) if added else "Nothing new - profile already had it"))
                t = last.get("tailor_resume")
                if t is not None:
                    txt = f"{t.get('generated', 0)} written, {t.get('applicable_count', 0)} supported"
                    if t.get("blocked"):
                        txt += f", {len(t['blocked'])} blocked (not in your profile)"
                    rows.append(("Suggested improvements", txt))
                ap = last.get("apply_suggestions")
                if ap is not None:
                    rows.append(("Saved as", f"New version {ap.get('version_number', '')}".strip() if ap.get("new_version_id") else "Nothing applied"))
                if rows:
                    st.dataframe(pd.DataFrame(rows, columns=["What", "Result"]), hide_index=True)
                missing = [i.get("label") for i in (v.get("match_items") or []) if not i.get("matched") and i.get("label")]
                if not missing:
                    missing = (run.get("pending_escalation") or {}).get("gaps") or []
                if missing:
                    st.markdown("**Still not covered:** " + " ".join(f"`{m}`" for m in missing[:10]))
                sk = (ing or {}).get("skills_added") or []
                if sk:
                    with st.expander(f"Skills picked up from your resume ({len(sk)})"):
                        st.markdown(" ".join(f"`{x}`" for x in sk))

        def build_summary(run: dict, events: list) -> list[str]:
            """Plain-English account of what the agent actually did, from its own results."""
            arts = (run.get("result_data") or {}).get("artifacts") or {}
            last: dict = {}
            for ev in events:
                if ev.get("event_type") != "STEP_EXECUTED":
                    continue
                m = re.search(r"Executed (\w+)", ev.get("summary", ""))
                res = result_of(ev)
                if m and res.get("ok"):
                    last[m.group(1)] = res.get("data") or {}
            out: list[str] = []
            n_req = arts.get("requirement_count")
            if n_req:
                out.append(f"📖 Read the job description and found **{n_req}** requirements.")
            scores = arts.get("version_scores") or {}
            labels = arts.get("version_labels") or {}
            if scores:
                parts = [f"{labels.get(k, short(k))}: {round(float(v), 1)}%" for k, v in scores.items()]
                out.append("📊 Compared your resume versions - " + ", ".join(parts) + ".")
            base_id = arts.get("base_version_id")
            start_score = scores.get(base_id) if base_id else None
            if base_id:
                out.append(f"📌 Started from **{labels.get(base_id, short(base_id))}**.")
            ing = last.get("ingest_resume")
            if ing is not None:
                bits = []
                if ing.get("skills_added"):
                    bits.append(f"**{len(ing['skills_added'])}** skills")
                if ing.get("projects_added"):
                    bits.append(f"**{len(ing['projects_added'])}** projects")
                if ing.get("experience_added"):
                    bits.append(f"**{len(ing['experience_added'])}** experience entries")
                if bits:
                    out.append("📥 Read your resume and added " + ", ".join(bits) + " to your profile.")
                    if ing.get("skills_added"):
                        out.append("- New skills: " + ", ".join(ing["skills_added"][:15]))
                else:
                    out.append("📥 Read your resume - your profile already had everything it mentions.")
            t = last.get("tailor_resume")
            if t is not None:
                blocked = t.get("blocked") or []
                line = (
                    f"✍️ Wrote **{t.get('generated', 0)}** suggested improvements: "
                    f"**{t.get('applicable_count', 0)}** are backed by your profile"
                )
                if blocked:
                    line += f", **{len(blocked)}** were blocked because your profile does not support them"
                if t.get("needs_review_count"):
                    line += f", {t['needs_review_count']} need your review"
                out.append(line + ".")
                for sug in (t.get("suggestions") or [])[:5]:
                    out.append(f"- {sug}")
            ap = last.get("apply_suggestions")
            if ap is not None:
                if ap.get("new_version_id"):
                    out.append(
                        f"💾 Applied **{ap.get('accepted_count', '?')}** changes and saved them as a new version "
                        f"(**{ap.get('version_number', 'new')}**)."
                    )
                else:
                    out.append("💾 Nothing was applied, because no suggestion was backed by your profile.")
            v = last.get("verify_match")
            if v is not None:
                final = v.get("match_score")
                tgt = run.get("target_score_pct")
                txt = f"🎯 Final match score: **{round(float(final), 1)}%**" if final is not None else "🎯 Checked the match"
                if start_score is not None and final is not None:
                    txt += f" (up from {round(float(start_score), 1)}%)"
                if tgt is not None:
                    txt += f", target was {tgt}%"
                out.append(txt + ".")
                missing = [i.get("label") for i in (v.get("match_items") or []) if not i.get("matched") and i.get("label")]
                if missing:
                    out.append("🔍 Still not covered: " + ", ".join(missing[:8]) + ".")
            return out

        def render_run(run_id: str) -> None:
            ok_r, run = api("GET", f"/agent/runs/{run_id}")
            ok_e, events_data = api("GET", f"/agent/runs/{run_id}/events")
            if not ok_r or not isinstance(run, dict):
                st.error(f"Could not load the run: {run}")
                return
            events = sorted(as_list(events_data) if ok_e else [], key=lambda e: e.get("seq", 0))
            status = run.get("status", "?")
            prev_key = f"prev_status_{run_id}"
            if st.session_state.get(prev_key) == "running" and status != "running":
                st.session_state[prev_key] = status
                st.rerun()  # re-enable the Start button once the run is no longer running
            st.session_state[prev_key] = status

            st.subheader(f"Run {short(run_id)}")
            m1, m2, m3, m4 = st.columns(4)
            m1.markdown(f"**Status**  \n:{STATUS_COLOR.get(status, 'gray')}[{status}]")
            m2.metric("Target score", run.get("target_score_pct", "-"))
            m3.metric("Best score", run.get("best_score_pct", "-"))
            m4.metric("New version", short(run.get("applied_resume_version_id")))

            # ---- the live trail: old lines are static, new lines are typed out one by one
            st.markdown("#### What the agent did")
            if not events:
                st.info("Starting...")
            seen_key = f"seen_{run_id}"
            seen = st.session_state.get(seen_key, len(events))
            for idx, ev in enumerate(events):
                etype = ev.get("event_type", "")
                icon = EVENT_ICONS.get(etype, "•")
                line = f"{icon} {humanize(ev)}"
                if is_simulated(ev):
                    line += "  _(simulated failure)_"
                if idx >= seen:
                    def typed(text=line):
                        for ch in text:
                            yield ch
                            time.sleep(0.008)
                    st.write_stream(typed())
                    time.sleep(0.25)
                elif etype in HIGHLIGHT:
                    st.markdown(f"**{line}**")
                else:
                    st.markdown(line)
            st.session_state[seen_key] = len(events)

            # ---- live ending: what is happening now, or how the run finished
            if status == "running":
                st.markdown(PULSE_CSS, unsafe_allow_html=True)
                plan = run.get("plan")
                steps = plan.get("steps", []) if isinstance(plan, dict) else (plan or [])
                todo = [x for x in steps if x.get("status") not in ("achieved", "superseded")]
                if todo:
                    now = STEP_TEXT.get(todo[0].get("tool"), "working on the next step").capitalize()
                    st.markdown(f'<span class="pulse">⏳ {now}...</span>', unsafe_allow_html=True)
                    for x in todo[1:]:
                        st.caption(f"⏳ Next: {STEP_TEXT.get(x.get('tool'), 'a step')}")
                else:
                    st.markdown('<span class="pulse">⏳ Working on the next step...</span>', unsafe_allow_html=True)
            elif status == "awaiting_human":
                st.markdown("⏸️ **Paused - the agent needs your answer below.**")
            elif status == "succeeded":
                st.markdown("🏁 **Finished.**")
            elif status in ("escalated", "failed"):
                st.markdown("🏁 **Stopped.** The run has ended.")

            # ---- what to do / what came out (at the end, where the eye lands)
            pending = run.get("pending_escalation")
            if status == "awaiting_human" and isinstance(pending, dict):
                render_summary(run, events, "What the agent has done so far")
                render_escalation(run_id, pending, run, events)
            elif status in ("succeeded", "escalated"):
                if status == "succeeded" and (run.get("result_data") or {}).get("human_decision") == "accept_gap":
                    st.info("You accepted the best result. Nothing unsupported was added to your resume.")
                render_summary(run, events, "Summary")
                render_result(run)

            show_tech = st.toggle("Show technical details", key=f"tech_{run_id}")
            if show_tech:
                render_technical(run, events)

            # ---- keep the newest activity in view
            scrolled_key = f"scrolled_{run_id}"
            if status == "running" or st.session_state.get(scrolled_key) != status or st.session_state.pop("scroll_trail", False):
                st.session_state[scrolled_key] = status
                scroll_to_bottom()


        run_id = st.session_state.run_id
        if run_id:
            # Refresh only while the run is working. A finished or paused run must stay still,
            # otherwise the download buttons are rebuilt every 2 s and a click finds a stale file.
            ok_st, cur = api("GET", f"/agent/runs/{run_id}")
            live = not ok_st or not isinstance(cur, dict) or cur.get("status") == "running"
            run_every = 2 if (auto_refresh and live) else None
            st.fragment(run_every=run_every)(render_run)(run_id)
        else:
            st.info("Start a run above to watch the agent plan, act, diagnose and replan.")


def bulk_jobs_box() -> None:
    with st.expander("⬆️ Add many job descriptions at once", expanded=False):
        n_jb = nonce("jobbulk")
        jfiles = st.file_uploader("Job descriptions", type=["pdf", "docx"], accept_multiple_files=True, key=f"jb_files_{n_jb}")
        if st.button("Add these jobs", key="jb_add"):
            if not jfiles:
                st.toast("Choose one or more files first.", icon="⚠️")
            else:
                ok_a, out = api("POST", "/cluster/jobs/bulk", timeout=180, files=[("files", (f.name, f.getvalue())) for f in jfiles])
                if ok_a:
                    st.toast(f"Added {len(out['added'])} jobs" + (f" ({len(out['skipped'])} already there)" if out["skipped"] else ""), icon="✅")
                    clear_form("jobbulk")
                    st.rerun()
                else:
                    st.error(out)


def bulk_resumes_box() -> None:
    ok_s, rows_s = api("GET", "/cluster/students")
    rows_s = as_list(rows_s) if ok_s else []
    with st.expander("⬆️ Add many resumes at once", expanded=False):
        n_st = nonce("stud")
        sfiles = st.file_uploader("Resumes", type=["pdf", "docx"], accept_multiple_files=True, key=f"stud_files_{n_st}")
        if st.button("Add these resumes", key="stud_add"):
            if not sfiles:
                st.toast("Choose one or more resumes first.", icon="⚠️")
            else:
                ok_a, out = api("POST", "/cluster/students/bulk", timeout=300, files=[("files", (f.name, f.getvalue())) for f in sfiles])
                if ok_a:
                    st.toast(f"Added {len(out['added'])} resumes" + (f" ({len(out['skipped'])} already there)" if out["skipped"] else ""), icon="✅")
                    clear_form("stud")
                    st.rerun()
                else:
                    st.error(out)
    st.markdown(f"**Stored candidate resumes ({len(rows_s)})**")
    if rows_s:
        st.dataframe(pd.DataFrame([{"Name": x["name"], "Resume": x.get("resume") or ""} for x in rows_s]), hide_index=True)
    else:
        st.caption("Nothing here yet.")


# ================================================================ cluster tab
STATUS_ICON = {"queued": "⏳ Waiting", "assigned": "📤 Sent", "running": "⚙️ Running", "done": "✅ Done", "failed": "❌ Failed"}
TASK_RESULT = {"succeeded": "Resume ready", "awaiting_human": "Needs more details from the student",
               "escalated": "Needs more details from the student", "failed": "Could not finish"}
STRATEGY_LABEL = {"round_robin": "Round-robin", "random": "Random", "least_loaded": "Least loaded"}

if SHOW_SCHEDULER_TAB:
    with tab_cluster:
        st.subheader("Distributed Application Scheduler")
        ok_w, wk = api("GET", "/cluster/workers")
        if not ok_w or not isinstance(wk, dict) or not wk.get("configured"):
            st.info("No workers are connected.")
        else:
            ok_jc, jobs_c = api("GET", "/jobs")
            jobs_c = as_list(jobs_c) if ok_jc else []
            job_names = {f"{j.get('title') or 'Untitled job'}" + (f" · {j.get('company')}" if j.get("company") else ""): j.get("id") for j in jobs_c}
            ok_st, studs = api("GET", "/cluster/students")
            studs = as_list(studs) if ok_st else []
            stud_names = {x["name"]: x["id"] for x in studs}
            resume_owner = {x.get("resume") or x["name"]: x["name"] for x in studs}  # resume file -> student name
            resume_ids = {x.get("resume") or x["name"]: x["id"] for x in studs}


            with st.container(border=True):
                st.markdown("**Applications to process**")
                cols_ = ["Resume", "Student", "Job"]
                if "cl_rows" not in st.session_state:
                    st.session_state["cl_rows"] = pd.DataFrame({c_: pd.Series([], dtype="object") for c_ in cols_})
                edited = st.data_editor(
                    st.session_state["cl_rows"], num_rows="dynamic", hide_index=True, use_container_width=True,
                    key=f"cl_editor_{st.session_state.get('cl_ed_nonce', 0)}",
                    column_order=cols_,
                    column_config={
                        "Resume": st.column_config.SelectboxColumn("Resume", options=list(resume_owner)),
                        "Student": st.column_config.TextColumn("Student (filled from the resume)", disabled=True),
                        "Job": st.column_config.SelectboxColumn("Job", options=list(job_names)),
                    })
                # the student's name follows the chosen resume
                fixed = edited.copy()
                fixed["Student"] = fixed["Resume"].map(lambda r_: resume_owner.get(r_) if isinstance(r_, str) else None)
                if not fixed["Student"].fillna("").equals(edited["Student"].fillna("")):
                    st.session_state["cl_rows"] = fixed.reset_index(drop=True)
                    st.session_state["cl_ed_nonce"] = st.session_state.get("cl_ed_nonce", 0) + 1
                    st.rerun()
                if st.button("➕ Add another row", key="cl_addrow"):
                    st.session_state["cl_rows"] = pd.concat([fixed, pd.DataFrame([{c_: None for c_ in cols_}])], ignore_index=True)
                    st.session_state["cl_ed_nonce"] = st.session_state.get("cl_ed_nonce", 0) + 1
                    st.rerun()
                valid = fixed.dropna(subset=["Resume", "Job"])
                n_tasks = len(valid)
                strat = st.radio("How should work be shared?", list(STRATEGY_LABEL), format_func=STRATEGY_LABEL.get,
                                 horizontal=True, key="cl_strat", index=2)
                tgt = st.slider("Target match (%)", 30, 100, 60, key="cl_tgt")
                if st.button(f"🚀 Submit {n_tasks} applications" if n_tasks else "🚀 Submit applications", type="primary", key="cl_go"):
                    if not n_tasks:
                        st.warning("Add at least one application first.")
                    else:
                        ok_b, out = api("POST", "/cluster/batch", json={
                            "applications": [{"student_id": resume_ids[r.Resume], "job_id": job_names[r.Job]}
                                             for r in valid.itertuples() if r.Resume in resume_ids and r.Job in job_names],
                            "strategy": strat, "target_score_pct": tgt,
                        })
                        st.toast(f"Submitted {n_tasks} applications ({STRATEGY_LABEL[strat]})" if ok_b else f"Could not send: {out}",
                                 icon="🚀" if ok_b else "⚠️")

            @st.fragment(run_every=1.5)
            def cluster_live() -> None:
                ok_w2, wk2 = api("GET", "/cluster/workers")
                workers = (wk2 or {}).get("workers", []) if ok_w2 and isinstance(wk2, dict) else []
                if workers:
                    st.markdown(f"**Workers in the pool: {sum(1 for w in workers if w['alive'] and w.get('enabled', True))} of {len(workers)}**")
                    for row in range(0, len(workers), 3):
                        cols = st.columns(3)
                        for col, w in zip(cols, workers[row:row + 3]):
                            with col.container(border=True):
                                pooled = w.get("enabled", True)
                                icon = "🔴" if not w["alive"] else ("🟢" if pooled else "⚪")
                                state = "Not responding" if not w["alive"] else ("In the pool" if pooled else "Standby")
                                st.markdown(f"{icon} **{w['name']}** · {state}")
                                if w["alive"]:
                                    st.caption(f"Process {w.get('pid', '?')} on {w.get('host', '?')}")
                                    st.progress(min(w["active"] / max(w["capacity"], 1), 1.0), text=f"Running {w['active']} of {w['capacity']}")
                                    st.caption(f"CPU: {w.get('cpu', 0):.0f}% · Finished: {w['completed']}")
                                    if pooled and st.button("➖ Remove from pool", key=f"cl_rm_{w['name']}"):
                                        api("POST", f"/cluster/workers/{w['name']}/pool", json={"enabled": False})
                                        st.toast(f"{w['name']} removed - it finishes its current tasks, then gets no more", icon="➖")
                                    if not pooled and st.button("➕ Add to pool", key=f"cl_add_{w['name']}"):
                                        api("POST", f"/cluster/workers/{w['name']}/pool", json={"enabled": True})
                                        st.toast(f"{w['name']} added to the pool", icon="➕")
                                else:
                                    st.caption("Not running")
                    with st.expander("Simulate a failure"):
                        alive = [w["name"] for w in workers if w["alive"]]
                        if alive:
                            pick = st.selectbox("Worker", alive, index=None, placeholder="Select a worker", key="cl_crash_pick")
                            if st.button("💥 Stop this worker", key="cl_crash"):
                                if pick:
                                    api("POST", f"/cluster/workers/{pick}/crash")
                                    st.toast(f"{pick} stopped", icon="💥")

                ok_t, rows = api("GET", "/cluster/tasks")
                rows = as_list(rows) if ok_t else []
                st.markdown("**Latest batch**")
                if not rows:
                    st.caption("Nothing sent yet.")
                else:
                    done_n = sum(1 for r in rows if r["status"] in ("done", "failed"))
                    st.progress(done_n / len(rows), text=f"{done_n} of {len(rows)} finished")
                    def _result(r):
                        if r["status"] == "failed":
                            return "Could not finish"
                        if r["status"] != "done":
                            return ""
                        return {"met": "Target met", "below": "Below target"}.get(r.get("result"), "")
                    df = pd.DataFrame([{
                        "Student": r.get("student") or "-",
                        "Job": r.get("job") or "-",
                        "Size": "Larger job" if r["load"] == "heavy" else "Smaller job",
                        "Status": STATUS_ICON.get(r["status"], r["status"]) + (" 🔁" if r["attempts"] else ""),
                        "Worker": r["worker"] or "-",
                        "Waited (s)": r["waited_s"], "Took (s)": r["took_s"],
                        "Before (%)": r.get("before"), "After (%)": r.get("after"),
                        "Result": _result(r),
                    } for r in rows])
                    pick = st.dataframe(df, hide_index=True, on_select="rerun", selection_mode="single-row", key="cl_tbl")
                    sel = (pick.get("selection", {}).get("rows") if isinstance(pick, dict) or hasattr(pick, "get") else None) or []
                    chosen = rows[sel[0]] if sel and sel[0] < len(rows) else None
                    if st.button("Details", key="cl_details", disabled=chosen is None or chosen["status"] not in ("done", "failed")):
                        st.session_state["cl_detail_run"] = chosen["run_id"]
                    if chosen and st.session_state.get("cl_detail_run") == chosen["run_id"]:
                        ok_d, det = api("GET", f"/cluster/tasks/{chosen['run_id']}")
                        if ok_d and isinstance(det, dict):
                            with st.container(border=True):
                                st.markdown(f"**{det.get('student') or '-'}** applying for **{det.get('job') or '-'}**"
                                            + (f" at {det['company']}" if det.get("company") else ""))
                                d1, d2, d3, d4 = st.columns(4)
                                d1.metric("Before", f"{det['before']}%" if det.get("before") is not None else "-")
                                d2.metric("After", f"{det['after']}%" if det.get("after") is not None else "-")
                                d3.metric("Target", f"{det['target']}%" if det.get("target") is not None else "-")
                                d4.metric("Processed by", det.get("worker") or "-")
                                facts = []
                                if det.get("resume_used"):
                                    facts.append(f"**Resume used:** {det['resume_used']}")
                                if det.get("requirements") is not None:
                                    facts.append(f"**Requirements in the job:** {det['requirements']}")
                                facts.append(f"**Improvements applied:** {det.get('improvements_applied', 0)}")
                                if det.get("skills_read"):
                                    facts.append("**Skills found in the resume:** " + ", ".join(det["skills_read"]))
                                facts.append("**Still missing:** " + (", ".join(det["missing"]) if det.get("missing") else "nothing flagged"))
                                if det.get("attempts"):
                                    facts.append(f"**Moved to another worker after a failure:** {det['attempts']} time(s)")
                                st.markdown("  \n".join(facts))

                ok_b2, batches = api("GET", "/cluster/batches")
                batches = as_list(batches) if ok_b2 else []
                finished = [b for b in batches if b["total_seconds"] is not None]
                if finished:
                    st.markdown("**Results so far**")
                    st.dataframe(pd.DataFrame([{
                        "Batch": b["batch_id"], "Sharing": STRATEGY_LABEL.get(b["strategy"], b["strategy"]),
                        "Tasks": b["tasks"], "Total time (s)": b["total_seconds"],
                        "Average time (s)": b["avg_seconds"], "Per minute": b["throughput_per_min"],
                        "Per worker": ", ".join(f"{k}: {v}" for k, v in sorted(b["per_worker"].items())),
                        "Moved after a failure": b["reassigned"],
                    } for b in finished]), hide_index=True)
                    chart = pd.DataFrame({"Total time (s)": [b["total_seconds"] for b in finished]},
                                         index=[f"{STRATEGY_LABEL.get(b['strategy'], b['strategy'])} ({b['batch_id'][:4]})" for b in finished])
                    st.bar_chart(chart)

            if st.button("🗑️ Clear history", key="cl_clear"):
                api("DELETE", "/cluster/history")
                st.toast("History cleared", icon="🗑️")
                st.rerun()

            cluster_live()


# ================================================================ management tabs
# These use the existing ResumeForge API, so everything can be managed from here.
def table(rows, cols):
    if not rows:
        st.caption("Nothing here yet.")
        return
    df = pd.DataFrame(rows)
    cols = [c for c in cols if c in df]
    df = df[cols] if cols else df
    df = df.rename(columns={c: COLUMN_LABELS.get(c, c.replace("_", " ").capitalize()) for c in df.columns})
    st.dataframe(df, hide_index=True)


with tab_jobs:
    st.subheader("Job descriptions")
    bulk_jobs_box()
    ok_j, jobs_now = api("GET", "/jobs")
    jobs_now = as_list(jobs_now) if ok_j else []
    if not jobs_now:
        st.caption("Nothing here yet.")
    for j in jobs_now:
        jid = j.get("id")
        left, right = st.columns([12, 1])
        label = f"{j.get('title') or 'Untitled job'}" + (f" · {j.get('company')}" if j.get("company") else "") + (f" · {j.get('location')}" if j.get("location") else "")
        with left.expander(label):
            ej_t = st.text_input("Title", value=j.get("title") or "", key=f"ej_t_{jid}")
            ej_c = st.text_input("Company", value=j.get("company") or "", key=f"ej_c_{jid}")
            ej_l = st.text_input("Location", value=j.get("location") or "", key=f"ej_l_{jid}")
            ej_r = st.text_area("Job description text", value=j.get("raw_text") or "", height=200, key=f"ej_r_{jid}")
            if st.button("Save changes", key=f"ej_save_{jid}"):
                ok_u, out = api("PUT", f"/jobs/{jid}", json={"title": ej_t, "company": ej_c, "location": ej_l, "raw_text": ej_r})
                st.toast("Job updated" if ok_u else f"Could not update: {out}", icon="✅" if ok_u else "⚠️")
                if ok_u:
                    st.rerun()
            ok_q, reqs = api("GET", f"/jobs/{jid}/requirements")
            reqs_list = as_list(reqs) if ok_q else []
            if reqs_list:
                st.markdown("**Requirements the resume is tailored to**")
                table(reqs_list, ["text", "importance"])
        if right.button("🗑️", key=f"del_job_{jid}", help="Delete this job"):
            st.session_state["confirm_del_job"] = jid
        if st.session_state.get("confirm_del_job") == jid:
            st.warning(f"Delete \"{j.get('title') or 'this job'}\"?")
            if st.button("Yes, delete it", key=f"del_job_yes_{jid}"):
                ok_d, out = api("DELETE", f"/jobs/{jid}")
                st.session_state.pop("confirm_del_job", None)
                st.toast("Job deleted" if ok_d else f"Could not delete: {out}", icon="🗑️" if ok_d else "⚠️")
                st.rerun()

    with st.expander("➕ Add a job"):
        jup = st.file_uploader("Upload the job description (PDF or Word) - or paste it below", type=["pdf", "docx"], key=f"job_file_{nonce('job')}")
        extracted = ""
        if jup is not None:
            try:
                extracted = extract_file_text(jup.name, jup.getvalue())
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not read that file: {exc}")
        tag = f"{nonce('job')}_{jup.name if jup is not None else 'paste'}"
        jr = st.text_area("Job description text", value=extracted, height=200, key=f"job_raw_{tag}")
        guess = guess_job_fields(jr)
        sig = abs(hash(jr)) % 100000  # refill the boxes when the text changes
        st.caption("Title, company and location are optional - they are filled in from the text when you leave them empty.")
        jt = st.text_input("Title (optional)", value=guess["title"], key=f"job_title_{tag}_{sig}")
        jc = st.text_input("Company (optional)", value=guess["company"], key=f"job_company_{tag}_{sig}")
        jl = st.text_input("Location (optional)", value=guess["location"], key=f"job_location_{tag}_{sig}")
        if st.button("Save job"):
            if not jr.strip():
                st.toast("Add the job description text first.", icon="⚠️")
            else:
                body = {"title": jt or guess["title"] or "Untitled job", "raw_text": jr}
                if jc or guess["company"]:
                    body["company"] = jc or guess["company"]
                if jl or guess["location"]:
                    body["location"] = jl or guess["location"]
                ok_c, out = api("POST", "/jobs", json=body)
                if ok_c:
                    st.toast("Job saved", icon="✅")
                    clear_form("job")
                    st.rerun()
                else:
                    st.error(out)

with tab_resumes:
    st.subheader("Resumes and their versions")
    if SHOW_SCHEDULER_TAB:
        bulk_resumes_box()
    ok_r, res_now = api("GET", "/resumes")
    res_now = as_list(res_now) if ok_r else []
    for r in res_now:
        with st.container(border=True):
            hc1, hc2 = st.columns([12, 1])
            hc1.markdown(f"**{r.get('title')}** · target role: {r.get('target_role') or '-'}")
            if hc2.button("🗑️", key=f"del_res_{r.get('id')}", help="Delete this resume"):
                st.session_state["confirm_del_res"] = r.get("id")
            if st.session_state.get("confirm_del_res") == r.get("id"):
                st.warning("Delete this resume and all its versions?")
                if st.button("Yes, delete it", key=f"del_res_yes_{r.get('id')}"):
                    ok_d, out = api("DELETE", f"/resumes/{r.get('id')}")
                    st.session_state.pop("confirm_del_res", None)
                    st.toast("Resume deleted" if ok_d else f"Could not delete: {out}", icon="🗑️" if ok_d else "⚠️")
                    st.rerun()
            with st.expander("✏️ Edit name / target role"):
                er_t = st.text_input("Title", value=r.get("title") or "", key=f"er_t_{r.get('id')}")
                er_r = st.text_input("Target role", value=r.get("target_role") or "", key=f"er_r_{r.get('id')}")
                if st.button("Save changes", key=f"er_save_{r.get('id')}"):
                    ok_u, out = api("PUT", f"/resumes/{r.get('id')}", json={"title": er_t, "target_role": er_r})
                    st.toast("Resume updated" if ok_u else f"Could not update: {out}", icon="✅" if ok_u else "⚠️")
                    if ok_u:
                        st.rerun()
            table(r.get("versions") or [], ["version_number", "change_summary"])
    with st.expander("➕ Create a resume"):
        n_res = nonce("res")
        rf = st.file_uploader("Upload your resume (PDF or Word) - optional", type=["pdf", "docx"], key=f"res_file_{n_res}")
        default_title = rf.name.rsplit(".", 1)[0].replace("_", " ") if rf is not None else ""
        rt = st.text_input("Title", value=default_title, key=f"res_title_{n_res}_{rf.name if rf is not None else ''}")
        rr = st.text_input("Target role (optional)", key=f"res_role_{n_res}")
        if st.button("Create resume"):
            if not rt.strip():
                st.toast("Give the resume a title or upload a file.", icon="⚠️")
            else:
                ok_c, out = api("POST", "/resumes", json={"title": rt.strip(), "target_role": rr})
                if ok_c and rf is not None and isinstance(out, dict) and out.get("id"):
                    ok_c, out = api("POST", f"/resumes/{out['id']}/versions/upload", files={"file": (rf.name, rf.getvalue())})
                if ok_c:
                    st.toast("Resume created", icon="✅")
                    clear_form("res")
                    st.rerun()
                else:
                    st.error(out)
    if res_now:
        rl = {f"{r.get('title')} ({short(r.get('id'))})": r.get("id") for r in res_now}
        rid = rl.get(st.selectbox("Add a version to", list(rl), key="ver_resume", index=None, placeholder="Select a resume"))
    if res_now and rid:
        with st.expander("⬆️ Upload a PDF or DOCX as a new version"):
            up = st.file_uploader("Resume file", type=["pdf", "docx"], key=f"ver_file_{nonce('ver')}")
            if up and st.button("Upload"):
                ok_c, out = api("POST", f"/resumes/{rid}/versions/upload",
                                files={"file": (up.name, up.getvalue())})
                if ok_c:
                    st.toast("Version uploaded", icon="✅")
                    clear_form("ver")
                    st.rerun()
                else:
                    st.error(out)

def field_widget(f: dict, value, key: str):
    """Draw one profile field and return its value as the API expects it."""
    kind, label = f["kind"], f["label"]
    if kind == "area":
        return st.text_area(label, value=value or "", height=100, key=key)
    if kind == "number":
        return st.number_input(label, value=float(value) if value not in (None, "") else None,
                               min_value=0.0, step=0.5, key=key)
    if kind == "select":
        opts = f["options"]
        idx = opts.index(value) if value in opts else None
        return st.selectbox(label, opts, index=idx, placeholder="Select (optional)", key=key)
    if kind == "lines":
        return st.text_area(label + " (one per line)", value="\n".join(value or []), height=100, key=key)
    if kind == "csv":
        return st.text_input(label + " (comma separated)", value=", ".join(value or []), key=key)
    return st.text_input(label, value=value or "", key=key)


def field_payload(fields: list, raw: dict) -> dict:
    out: dict = {}
    for f in fields:
        v = raw.get(f["key"])
        if f["kind"] == "lines":
            v = [x.strip() for x in (v or "").splitlines() if x.strip()]
        elif f["kind"] == "csv":
            v = [x.strip() for x in (v or "").split(",") if x.strip()]
        elif f["kind"] == "number":
            v = float(v) if v not in (None, "") else None
        out[f["key"]] = v
    return out


def profile_section(heading: str, singular: str, path: str, fields: list, title_fn, required: tuple) -> None:
    ok_i, items = api("GET", path)
    items = as_list(items) if ok_i else []
    st.markdown(f"#### {heading}")
    if not items:
        st.caption("Nothing here yet.")
    for it in items:
        iid = it.get("id")
        left, right = st.columns([12, 1])
        with left.expander(title_fn(it)):
            raw = {f["key"]: field_widget(f, it.get(f["key"]), f"pf_{path}_{iid}_{f['key']}") for f in fields}
            if st.button("Save changes", key=f"pf_save_{path}_{iid}"):
                ok_u, out = api("PUT", f"{path}/{iid}", json=field_payload(fields, raw))
                st.toast(f"{singular} updated" if ok_u else f"Could not update: {out}", icon="✅" if ok_u else "⚠️")
                if ok_u:
                    st.rerun()
        if right.button("🗑️", key=f"pf_del_{path}_{iid}", help=f"Delete this {singular.lower()}"):
            st.session_state["confirm_del_pf"] = iid
        if st.session_state.get("confirm_del_pf") == iid:
            st.warning(f"Delete this {singular.lower()}?")
            if st.button("Yes, delete it", key=f"pf_del_yes_{path}_{iid}"):
                ok_d, out = api("DELETE", f"{path}/{iid}")
                st.session_state.pop("confirm_del_pf", None)
                st.toast(f"{singular} deleted" if ok_d else f"Could not delete: {out}", icon="🗑️" if ok_d else "⚠️")
                st.rerun()
    with st.expander(f"➕ Add {singular.lower()}"):
        n = nonce(path)
        raw = {f["key"]: field_widget(f, None, f"pf_new_{path}_{n}_{f['key']}") for f in fields}
        if st.button(f"Add {singular.lower()}", key=f"pf_add_{path}_{n}"):
            body = {k: v for k, v in field_payload(fields, raw).items() if v not in (None, "", [])}
            missing = [r for r in required if not body.get(r)]
            if missing:
                st.toast("Fill in: " + ", ".join(missing), icon="⚠️")
            else:
                ok_c, out = api("POST", path, json=body)
                if ok_c:
                    st.toast(f"{singular} added", icon="✅")
                    clear_form(path)
                    st.rerun()
                else:
                    st.error(out)


LEVELS = ["beginner", "intermediate", "advanced", "expert"]
SKILL_FIELDS = [
    {"key": "name", "label": "Skill", "kind": "text"},
    {"key": "category", "label": "Category", "kind": "text"},
    {"key": "proficiency", "label": "Level", "kind": "select", "options": LEVELS},
    {"key": "years_of_experience", "label": "Years of experience", "kind": "number"},
]
EXPERIENCE_FIELDS = [
    {"key": "title", "label": "Job title", "kind": "text"},
    {"key": "company", "label": "Company", "kind": "text"},
    {"key": "location", "label": "Location", "kind": "text"},
    {"key": "start_date", "label": "Start date", "kind": "text"},
    {"key": "end_date", "label": "End date", "kind": "text"},
    {"key": "description", "label": "Description", "kind": "area"},
    {"key": "achievements", "label": "Achievements", "kind": "lines"},
]
PROJECT_FIELDS = [
    {"key": "name", "label": "Project name", "kind": "text"},
    {"key": "description", "label": "Description", "kind": "area"},
    {"key": "technologies", "label": "Technologies", "kind": "csv"},
    {"key": "role", "label": "Your role", "kind": "text"},
    {"key": "start_date", "label": "Start date", "kind": "text"},
    {"key": "end_date", "label": "End date", "kind": "text"},
    {"key": "achievements", "label": "Achievements", "kind": "lines"},
]

if SHOW_AGENT_TAB:  # single-profile view, only used together with the career-agent tab
    with tab_profile:
        st.subheader("Your profile")
        st.caption("Only what is written here is used in your resume. Anything missing stays out of your resume.")
        ok_p, prof = api("GET", "/profile")
        prof = prof if ok_p and isinstance(prof, dict) else {}
        with st.expander(f"👤 {prof.get('full_name') or 'Your details'} - {prof.get('headline') or 'add a headline'}"):
            pf_name = st.text_input("Full name", value=prof.get("full_name") or "", key="pf_name")
            pf_head = st.text_input("Headline", value=prof.get("headline") or "", key="pf_head")
            pf_sum = st.text_area("Summary", value=prof.get("summary") or "", height=100, key="pf_sum")
            pf_yrs = st.number_input("Years of experience", value=float(prof.get("years_of_experience") or 0), min_value=0.0, step=0.5, key="pf_yrs")
            if st.button("Save details", key="pf_save_main"):
                ok_u, out = api("PUT", "/profile", json={"full_name": pf_name, "headline": pf_head, "summary": pf_sum, "years_of_experience": pf_yrs})
                st.toast("Profile updated" if ok_u else f"Could not update: {out}", icon="✅" if ok_u else "⚠️")
                if ok_u:
                    st.rerun()

        profile_section("Skills", "Skill", "/profile/skills", SKILL_FIELDS,
                        lambda i: f"{i.get('name')}" + (f" · {i.get('proficiency')}" if i.get("proficiency") else ""), ("name",))
        profile_section("Experience", "Experience", "/profile/experience", EXPERIENCE_FIELDS,
                        lambda i: f"{i.get('title')} · {i.get('company')}", ("title", "company"))
        profile_section("Projects", "Project", "/profile/projects", PROJECT_FIELDS,
                        lambda i: f"{i.get('name')}", ("name",))

        with st.expander("🧹 Start with an empty profile"):
            st.caption(
                "Removes every skill, experience entry and project (and resets years of experience to 0), "
                "so only what is read from your resume plus what you add later is used."
            )
            if st.checkbox("Yes, remove them all", key=f"clear_profile_ok_{nonce('clr')}"):
                if st.button("Remove everything", key="clear_profile_go"):
                    for path in ("/profile/skills", "/profile/experience", "/profile/projects"):
                        ok_l, rows = api("GET", path)
                        for row in (as_list(rows) if ok_l else []):
                            api("DELETE", f"{path}/{row.get('id')}")
                    api("PUT", "/profile", json={"years_of_experience": 0})
                    clear_form("clr")
                    st.toast("Profile cleared", icon="🧹")
                    st.rerun()
