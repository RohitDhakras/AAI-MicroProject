"""Diagnoser component for the Career Agent.

Responsibility:
    Inspect a failed/mismatched VerificationVerdict and ExecutionOutcome to
    produce a root-cause DiagnosisReport.  All logic is rule-based; no LLM.

Input:
    step    – AgentStep that just failed/mismatched
    outcome – ExecutionOutcome from Executor
    verdict – VerificationVerdict from Verifier
    ctx     – RunContext (provides target_score_pct, artifacts with scores/items)

Output:
    DiagnosisReport with cause, detail, and retryable flag

Cause taxonomy (distinguished from ctx/outcome):
    transient_tool_error      – outcome.transient is True
    unsupported_claim_blocked – Truth Guard rejected the suggestion
    evidence_gap              – verify_match.match_items shows missing required skills
    wording_gap               – match score low but all required items present (phrasing issue)
    empty_output              – tool returned ok=True but no usable data
    low_confidence_source     – parse_jd used llm_fallback source
    weak_base_version         – select_base_version score below threshold (50)
    score_below_target        – verify_match below target but cause unknown
    unknown                   – catch-all
"""

from app.services.agent.schemas import (
    AgentStep,
    DiagnosisReport,
    ExecutionOutcome,
    RunContext,
    VerificationVerdict,
)


class Diagnoser:
    """Classifies the root cause of a step failure into a named cause string.

    Rule priority (first match wins):
    1.  outcome.transient                        → transient_tool_error (retryable)
    2.  "Truth Guard" in reasons                 → unsupported_claim_blocked (not retryable)
    3.  outcome.ok and data is empty             → empty_output (retryable)
    4.  data.source == "llm_fallback"            → low_confidence_source (retryable)
    5.  step.tool == "select_base_version"
        and data.score < 50                      → weak_base_version (not retryable, switch needed)
    6.  step.tool == "verify_match":
        6a. missing required match_items exist   → evidence_gap (escalatable)
        6b. score low but all items present      → wording_gap (retryable)
        6c. fallback                             → score_below_target (retryable)
    7.  outcome.error_code present               → named cause from error_code
    8.  fallback                                 → unknown (retryable)
    """

    @staticmethod
    def diagnose(
        step: AgentStep,
        outcome: ExecutionOutcome,
        verdict: VerificationVerdict,
        ctx: RunContext,
    ) -> DiagnosisReport:
        """Classify why a step failed and whether it can be retried.

        Args:
            step:    The plan step that failed.
            outcome: Raw tool output from Executor.
            verdict: Verification result from Verifier.
            ctx:     RunContext with target_score_pct and runtime artifacts.

        Returns:
            DiagnosisReport with cause, detail, retryable.
        """
        data = outcome.data or {}
        reasons_text = " ".join(verdict.reasons)

        # Rule 1: transient tool error (timeout, injected_timeout, network, etc.)
        if outcome.transient:
            return DiagnosisReport(
                cause="transient_tool_error",
                detail=f"error_code={outcome.error_code}",
                retryable=True,
            )

        # Rule 2: Truth Guard rejection
        if verdict.blocked_by_truth_guard or "Truth Guard" in reasons_text or "unsupported claim" in reasons_text.lower():
            return DiagnosisReport(
                cause="unsupported_claim_blocked",
                detail=reasons_text,
                retryable=False,
            )

        # Rule 3: empty output despite ok=True
        if outcome.ok and not data:
            return DiagnosisReport(
                cause="empty_output",
                detail=f"step={step.tool} returned no data",
                retryable=True,
            )

        # Rule 4: silent LLM fallback on parse_jd
        if data.get("source") == "llm_fallback":
            return DiagnosisReport(
                cause="low_confidence_source",
                detail="parse_jd used llm_fallback instead of structured parser",
                # A silent fallback rarely fixes itself on retry; switch extractor instead.
                retryable=False,
            )

        # Rule 5: weak base version score
        if step.tool == "select_base_version":
            score = data.get("score", 100)
            if score < ctx.base_version_score_threshold:
                return DiagnosisReport(
                    cause="weak_base_version",
                    detail=f"base version score {score} < {ctx.base_version_score_threshold}",
                    retryable=False,
                )

        # Rule 6: verify_match sub-classification
        if step.tool == "verify_match":
            match_score = data.get("match_score", 0)
            match_items: list[dict] = data.get("match_items", [])

            # 6a - evidence gap: required skill/experience explicitly missing
            missing_required = [
                item for item in match_items
                if item.get("required") and not item.get("matched")
            ]
            if missing_required:
                missing_labels = [item.get("label", "?") for item in missing_required]
                return DiagnosisReport(
                    cause="evidence_gap",
                    detail=(
                        f"match_score={match_score}% "
                        f"missing_required={missing_labels[:3]}"
                    ),
                    retryable=False,  # needs human evidence; escalate
                    evidence={"unmet_requirements": missing_labels}
                )

            # Re-tailoring checks for target_unreachable
            has_no_grounded_suggestions = not data.get("grounded_suggestions", True)
            # After one reroute (e.g. a re_tailor that changed nothing) stop re-planning.
            reroute_count = getattr(step, "reroute_count", 0)

            if reroute_count >= 1 or has_no_grounded_suggestions:
                return DiagnosisReport(
                    cause="target_unreachable",
                    detail=f"match_score={match_score}% target={ctx.target_score_pct}%. Reroute count or no suggestions.",
                    retryable=False,
                    evidence={"closest_score": match_score}
                )

            # 6b - wording gap: all required items present but score still low
            if match_items and not missing_required:
                return DiagnosisReport(
                    cause="wording_gap",
                    detail=(
                        f"match_score={match_score}% "
                        f"target={ctx.target_score_pct}% all_required_present=True"
                    ),
                    retryable=False, # Handled as a reroute (re_tailor) not simple retry
                )

            # 6c - score below target, no item-level data to distinguish further
            return DiagnosisReport(
                cause="score_below_target",
                detail=f"match_score={match_score}% target={ctx.target_score_pct}%",
                retryable=False, # Handled as a reroute
            )

        # Rule 7: named error codes
        if outcome.error_code:
            return DiagnosisReport(
                cause=outcome.error_code,
                detail=outcome.error_code,
                retryable=not outcome.error_code.startswith("injected_"),
            )

        # Rule 8: catch-all
        return DiagnosisReport(
            cause="unknown",
            detail=reasons_text or "no additional detail",
            retryable=True,
        )
