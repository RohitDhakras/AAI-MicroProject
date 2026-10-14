"""EscalationGuard component for the Career Agent.

The agent may improve a resume only with facts the candidate has actually
supplied.  When it reaches the edge of that authority (a required skill with no
evidence, a target it cannot honestly reach, repeated failures) it must stop
and hand the decision to a human.  This component turns "the DecisionMaker
chose to escalate" into a clear, actionable report for that human.

Rule-based, no LLM.
"""

from __future__ import annotations

from typing import Any

from app.services.agent.schemas import AgentStep, Decision, DiagnosisReport, RunContext

_OPTIONS_WITH_GAPS = [
    {
        "action": "evidence_added",
        "label": "I added the missing evidence - re-run tailoring",
        "effect": "Keeps all completed steps; re-tailors, re-applies and re-verifies only.",
    },
    {
        "action": "accept_gap",
        "label": "Accept the gap - finish with the best result so far",
        "effect": "Ends the run as succeeded-with-gaps; nothing unsupported is added.",
    },
    {
        "action": "abort",
        "label": "Abort this run",
        "effect": "Ends the run; no further changes are made.",
    },
]

_OPTIONS_NO_GAPS = [
    {
        "action": "accept_gap",
        "label": "Accept the best result so far",
        "effect": "Ends the run with the best version produced.",
    },
    {
        "action": "abort",
        "label": "Abort this run",
        "effect": "Ends the run; no further changes are made.",
    },
]


class EscalationGuard:
    """Builds the human-facing escalation report at the agent's authority limit."""

    @staticmethod
    def build_report(
        step: AgentStep,
        diagnosis: DiagnosisReport,
        decision: Decision,
        ctx: RunContext,
    ) -> dict[str, Any]:
        gaps: list[str] = list(
            decision.params.get("gaps") or diagnosis.evidence.get("unmet_requirements") or []
        )
        gaps = list(dict.fromkeys(gaps))  # drop duplicates, keep order
        if not gaps:
            # e.g. the base resume was too far from the job to build on: report what it lacks
            by_version = ctx.artifacts.get("version_gaps") or {}
            gaps = list(dict.fromkeys(by_version.get(ctx.artifacts.get("base_version_id")) or []))
        closest = ctx.artifacts.get("best_score_pct")
        if closest is None:
            closest = diagnosis.evidence.get("closest_score")
        if closest is None:
            scores = ctx.artifacts.get("version_scores") or {}
            closest = scores.get(ctx.artifacts.get("base_version_id"))
            if closest is not None:
                closest = round(float(closest), 1)

        reason = decision.params.get("reason") or diagnosis.detail or decision.reason
        authority_limit = (
            "The agent only uses facts from the candidate's profile. It will not "
            "invent skills, experience or metrics to reach the target."
        )
        return {
            "reason": f"{diagnosis.cause}: {reason}",
            "failed_step": step.key,
            "cause": diagnosis.cause,
            "gaps": gaps,
            "target_score_pct": ctx.target_score_pct,
            "closest_score_pct": closest,
            "authority_limit": authority_limit,
            "options": _OPTIONS_WITH_GAPS if gaps else _OPTIONS_NO_GAPS,
        }
