"""DecisionMaker component for the Career Agent."""

from app.services.agent.schemas import (
    AgentStep,
    AlternativeSet,
    Decision,
    DiagnosisReport,
    RunContext,
)

_ACTION_PRIORITY = ["retry", "drop_claim", "switch_base", "re_tailor", "substitute", "reroute", "escalate"]

_ACTION_CATEGORY = {
    "retry": "retry",
    "drop_claim": "reroute",
    "switch_base": "reroute",
    "re_tailor": "reroute",
    "substitute": "reroute",
    "reroute": "reroute",
    "escalate": "escalate"
}

class DecisionMaker:
    """Picks the best action from AlternativeSet using priority rules."""

    @staticmethod
    def decide(
        step: AgentStep,
        diagnosis: DiagnosisReport,
        alternatives: AlternativeSet,
        ctx: RunContext,
    ) -> Decision:
        candidates = list(alternatives.alternatives)
        rejected = []

        if not diagnosis.retryable:
            for c in candidates:
                if c.action == "retry":
                    rejected.append({"action": "retry", "reason": "cause not retryable"})
            candidates = [c for c in candidates if c.action != "retry"]
            
        if step.attempt_count >= ctx.max_attempts_per_step:
            for c in candidates:
                if c.action == "retry":
                    rejected.append({"action": "retry", "reason": "attempt cap reached"})
            candidates = [c for c in candidates if c.action != "retry"]
            
        reroute_count = getattr(step, "reroute_count", 0)
        if reroute_count >= ctx.max_reroutes_per_step:
            for c in candidates:
                if _ACTION_CATEGORY.get(c.action, "escalate") == "reroute":
                    rejected.append({"action": c.action, "reason": "reroute cap reached"})
            candidates = [c for c in candidates if _ACTION_CATEGORY.get(c.action, "escalate") != "reroute"]

        if not candidates:
            return Decision(
                action="escalate",
                category="escalate",
                reason="no viable alternatives after pruning",
                params={},
                rejected=rejected
            )

        def priority(alt) -> int:
            try:
                return _ACTION_PRIORITY.index(alt.action)
            except ValueError:
                return len(_ACTION_PRIORITY)

        best = min(candidates, key=priority)
        
        for c in candidates:
            if c != best:
                rejected.append({"action": c.action, "reason": f"lower priority than {best.action}"})

        reason = (
            f"cause={diagnosis.cause} attempt={step.attempt_count}/"
            f"{ctx.max_attempts_per_step} reroute={reroute_count}/"
            f"{ctx.max_reroutes_per_step} -> {best.action}"
        )
        
        return Decision(
            action=best.action, 
            category=_ACTION_CATEGORY.get(best.action, "escalate"), 
            reason=reason, 
            params=best.params,
            rejected=rejected
        )
