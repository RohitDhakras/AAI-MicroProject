"""Verifier component for the Career Agent."""

from app.services.agent.schemas import AgentStep, ExecutionOutcome, VerificationVerdict, RunContext

class Verifier:
    """Verifies if the output of a step meets its success criteria."""

    @staticmethod
    def verify(step: AgentStep, outcome: ExecutionOutcome, ctx: RunContext) -> VerificationVerdict:
        """Evaluate the execution outcome against the step's criteria.
        
        Args:
            step: The executed step.
            outcome: The outcome returned by Executor.
            ctx: Execution context containing targets.
            
        Returns:
            VerificationVerdict with status (achieved, mismatch, failed) and reasons.
        """
        if not outcome.ok:
            return VerificationVerdict(status="failed", reasons=[outcome.error_code or "Unknown error"])

        data = outcome.data or {}

        if step.tool == "parse_jd":
            if data.get("source") == "llm_fallback":
                return VerificationVerdict(status="mismatch", reasons=["Silent LLM fallback detected"])
            if not data.get("status") == "parsed":
                return VerificationVerdict(status="failed", reasons=["Requirements not extracted"])

        elif step.tool == "score_candidate_versions":
            scores = data.get("scores", {})
            if not scores:
                return VerificationVerdict(status="mismatch", reasons=["No versions scored"])

        elif step.tool == "select_base_version":
            # A score below ctx.base_version_score_threshold means the best available version is too weak;
            # Diagnoser will classify this as weak_base_version.
            score = data.get("score", 100)
            if not data.get("base_version"):
                return VerificationVerdict(status="mismatch", reasons=["No usable base version left to try"])
            if score < ctx.base_version_score_threshold:
                return VerificationVerdict(
                    status="mismatch",
                    reasons=[f"Best base version score {score} is below threshold {ctx.base_version_score_threshold}"],
                )
            if not data.get("base_version"):
                return VerificationVerdict(status="failed", reasons=["No base version selected"])

        elif step.tool == "tailor_resume":
            blocked = data.get("blocked") or []
            if blocked:
                first = blocked[0]
                return VerificationVerdict(
                    status="mismatch",
                    reasons=[
                        f"Truth Guard rejected {len(blocked)} unsupported claim(s): "
                        f"{first.get('truth_guard_status')} - {first.get('reason') or first.get('text', '')[:80]}"
                    ],
                    blocked_by_truth_guard=True,
                )
            # Zero applicable suggestions is a legitimate outcome (resume already
            # covers what the profile can support); apply_suggestions will skip.

        elif step.tool == "apply_suggestions":
            if not data.get("new_version_id") and not data.get("skipped"):
                return VerificationVerdict(status="failed", reasons=["New version not created"])

        elif step.tool == "verify_match":
            score = data.get("match_score", 0)
            if score < ctx.target_score_pct:
                return VerificationVerdict(
                    status="mismatch",
                    reasons=[f"Score {score}% is below target {ctx.target_score_pct}%"]
                )

        return VerificationVerdict(status="achieved")
