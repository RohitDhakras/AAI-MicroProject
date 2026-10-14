"""PlanReviser component for the Career Agent."""

from __future__ import annotations

from app.services.agent.schemas import AgentStep, Decision, PlanRevision


class PlanReviser:
    """Mutates the plan based on the DecisionMaker's chosen action."""

    @staticmethod
    def revise(
        plan: list[AgentStep],
        decision: Decision,
        step: AgentStep,
        current_revision: int,
    ) -> PlanRevision:
        new_revision = current_revision + 1
        superseded_keys: list[str] = []

        # Count the reroute on the step that actually failed.  Diagnoser and
        # DecisionMaker read step.reroute_count to stop endless re-planning
        # (after N reroutes of the same step they give up and escalate).
        if decision.category == "reroute":
            step.reroute_count += 1

        if decision.action == "retry":
            step.status = "pending"
            step.plan_revision = new_revision

        elif decision.action == "drop_claim":
            for s in plan:
                if s.status == "achieved":
                    continue
                if s.tool in ("tailor_resume", "apply_suggestions"):
                    s.status = "pending"
                    s.attempt_count = 0
                    s.plan_revision = new_revision

        elif decision.action == "switch_base":
            downstream = ["select_base_version", "ingest_resume", "tailor_resume", "apply_suggestions", "verify_match"]
            for s in plan:
                if s.status == "achieved":
                    continue
                if s.tool in downstream:
                    s.status = "pending"
                    s.attempt_count = 0
                    s.plan_revision = new_revision
                    
        elif decision.action == "re_tailor":
            # Tailoring and applying already ran (and were "achieved"), but the
            # result still missed the target, so they must run again.  Only the
            # steps BEFORE tailoring (parse, score, select) stay untouched.
            downstream = ["tailor_resume", "apply_suggestions", "verify_match"]
            for s in plan:
                if s.tool in downstream:
                    s.status = "pending"
                    s.attempt_count = 0
                    s.plan_revision = new_revision
                    
        elif decision.action == "substitute":
            for s in plan:
                if s.status == "achieved":
                    continue
                if s.tool == "parse_jd":
                    s.status = "pending"
                    s.attempt_count = 0
                    s.plan_revision = new_revision

        elif decision.action == "reroute":
            step.status = "superseded"
            step.plan_revision = new_revision
            superseded_keys.append(step.key)

        elif decision.action == "escalate":
            pass

        return PlanRevision(
            revision_number=new_revision,
            superseded_keys=superseded_keys,
            updated_steps=list(plan),
        )
