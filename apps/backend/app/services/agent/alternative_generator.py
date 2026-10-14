"""AlternativeGenerator component for the Career Agent.

Responsibility:
    Given a DiagnosisReport and the current step, propose an ordered list of
    alternative recovery actions for DecisionMaker to choose from.  All
    logic is rule-based; no LLM.

Input:
    step      – AgentStep that failed
    diagnosis – DiagnosisReport from Diagnoser
    ctx       – RunContext (provides attempt caps and artifacts)

Output:
    AlternativeSet — ordered list of {action, params} dicts
"""

from app.services.agent.schemas import (
    AgentStep,
    AlternativeOption,
    AlternativeSet,
    DiagnosisReport,
    RunContext,
)

class AlternativeGenerator:
    """Produces an ordered list of recovery alternatives from a diagnosis.

    Pruning rules applied before returning:
    - If attempt_count >= max_attempts_per_step, "retry" is removed.
    - If no alternatives remain, escalate is appended.
    """

    @staticmethod
    def generate(
        step: AgentStep,
        diagnosis: DiagnosisReport,
        ctx: RunContext,
    ) -> AlternativeSet:
        
        alternatives: list[AlternativeOption] = []
        
        if diagnosis.cause == "transient_tool_error":
            alternatives = [
                AlternativeOption(action="retry", description="Retry the tool", preserves_steps=True),
                AlternativeOption(action="escalate", description="Escalate if errors persist", requires_human=True, params={"reason": "transient errors exhausted"})
            ]
        elif diagnosis.cause == "unsupported_claim_blocked":
            alternatives = [
                AlternativeOption(action="drop_claim", description="Drop unsupported claim", preserves_steps=False),
                AlternativeOption(action="reroute", description="Skip apply_suggestions", preserves_steps=False, params={"skip_tool": "apply_suggestions"}),
                AlternativeOption(action="escalate", description="Escalate unsupported claim", requires_human=True, params={"reason": "unsupported claim cannot be resolved"})
            ]
        elif diagnosis.cause == "empty_output":
            alternatives = [
                AlternativeOption(action="retry", description="Retry the tool", preserves_steps=True),
                AlternativeOption(action="escalate", description="Escalate if output remains empty", requires_human=True, params={"reason": "repeated empty output"})
            ]
        elif diagnosis.cause == "low_confidence_source":
            alternatives = [
                AlternativeOption(
                    action="substitute", 
                    description="Use deterministic JD extractor", 
                    tradeoff="Less flexible but more reliable",
                    preserves_steps=False,
                    params={"substitute_tool": "deterministic_extractor"}
                ),
                AlternativeOption(action="retry", description="Retry the LLM tool", preserves_steps=True),
                AlternativeOption(action="escalate", description="Escalate if low confidence persists", requires_human=True, params={"reason": "low confidence on JD parse persists"})
            ]
        elif diagnosis.cause == "weak_base_version":
            if ctx.base_resume_version_id:
                alternatives = [
                    AlternativeOption(
                        action="switch_base", 
                        description="Switch to alternate base version",
                        tradeoff="Discards current tailoring progress",
                        preserves_steps=False,
                        params={"target_version_id": ctx.base_resume_version_id}
                    ),
                    AlternativeOption(action="escalate", description="Escalate if no acceptable base", requires_human=True, params={"reason": "no acceptable base version"})
                ]
            else:
                alternatives = [
                    AlternativeOption(action="escalate", description="Escalate if no acceptable base", requires_human=True, params={"reason": "no acceptable base version"})
                ]
        elif diagnosis.cause == "wording_gap":
            alternatives = [
                AlternativeOption(
                    action="re_tailor",
                    description="Re-tailor emphasizing existing evidence",
                    tradeoff="Might discard some unsupported optimizations",
                    preserves_steps=False,
                    params={"grounded_only": True}
                ),
                AlternativeOption(action="escalate", description="Escalate if wording gap persists", requires_human=True, params={"reason": "wording gap unresolved"})
            ]
        elif diagnosis.cause == "evidence_gap":
            alternatives = [
                AlternativeOption(
                    action="escalate",
                    description="Escalate for human input to provide missing evidence",
                    requires_human=True,
                    params={"reason": "missing evidence", "gaps": diagnosis.evidence.get("unmet_requirements", [])}
                )
            ]
        elif diagnosis.cause == "target_unreachable":
            alternatives = [
                AlternativeOption(
                    action="escalate",
                    description="Escalate as target score is unreachable automatically",
                    requires_human=True,
                    params={"reason": "target unreachable", "closest_score": diagnosis.evidence.get("closest_score", 0)}
                )
            ]
        elif diagnosis.cause == "score_below_target":
            alternatives = [
                AlternativeOption(action="retry", description="Retry verify_match", preserves_steps=True),
                AlternativeOption(action="escalate", description="Escalate if score remains below target", requires_human=True, params={"reason": "match score persistently below target"})
            ]
        else:
            alternatives = [
                AlternativeOption(action="escalate", description="Unhandled cause", requires_human=True, params={"reason": f"unhandled cause: {diagnosis.cause}"})
            ]

        # Prune "retry" if attempt cap reached
        if step.attempt_count >= ctx.max_attempts_per_step:
            alternatives = [a for a in alternatives if a.action != "retry"]
            
        # Below target can't be retried
        if diagnosis.cause == "score_below_target" and not diagnosis.retryable:
            alternatives = [a for a in alternatives if a.action != "retry"]

        # Ensure there is always at least one option
        if not alternatives:
            alternatives = [AlternativeOption(action="escalate", description="All alternatives exhausted", requires_human=True, params={"reason": "all alternatives exhausted"})]

        return AlternativeSet(alternatives=alternatives)
