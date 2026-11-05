"""Data structures (schemas) for Career Agent components.

All components use these typed inputs/outputs so Orchestrator._invoke
can log them uniformly without knowing their internals.
"""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator


class AgentStep(BaseModel):
    """One node in the plan graph."""

    key: str
    tool: str
    depends_on: list[str] = Field(default_factory=list)
    success_criteria: str
    status: Literal["pending", "achieved", "failed", "mismatch", "superseded", "awaiting_human"] = "pending"
    attempt_count: int = 0
    reroute_count: int = 0
    plan_revision: int = 1


class ExecutionOutcome(BaseModel):
    """Raw output from Executor.run_step."""

    ok: bool
    data: dict[str, Any] | None = None
    error_code: str | None = None
    transient: bool = False
    simulated: bool = False          # True when produced by fault injection
    artifacts_created: list[str] = Field(default_factory=list)


class VerificationVerdict(BaseModel):
    status: Literal["achieved", "mismatch", "failed"]
    reasons: list[str] = Field(default_factory=list)
    blocked_by_truth_guard: bool = False

class DiagnosisReport(BaseModel):
    cause: str
    detail: str = ""
    retryable: bool = True
    evidence: dict[str, Any] = Field(default_factory=dict)

class AlternativeOption(BaseModel):
    action: str
    description: str = ""
    tradeoff: str = ""
    preserves_steps: bool = False
    requires_human: bool = False
    params: dict[str, Any] = Field(default_factory=dict)

class AlternativeSet(BaseModel):
    alternatives: list[AlternativeOption] = Field(default_factory=list)

class Decision(BaseModel):
    action: Literal["retry", "switch_base", "drop_claim", "escalate", "reroute", "re_tailor", "substitute"]
    category: Literal["retry", "reroute", "escalate"]
    reason: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    rejected: list[dict[str, str]] = Field(default_factory=list)

class PlanRevision(BaseModel):
    revision_number: int
    superseded_keys: list[str] = Field(default_factory=list)
    updated_steps: list[AgentStep]

class RunContext(BaseModel):
    run_id: str
    job_id: str
    user_id: str = "00000000-0000-0000-0000-000000000001"  # whose profile/resumes this run works on
    base_resume_version_id: str | None = None
    target_score_pct: int = 80
    auto_finish: bool = False  # batch mode: never wait for a person; finish with the scores reached
    fault_injection: dict[str, Any] | None = None
    artifacts: dict[str, Any] = Field(default_factory=dict)
    # Live DB session, set by the Orchestrator at run start. Never serialised.
    db: Any = Field(default=None, exclude=True, repr=False)
    max_attempts_per_step: int = 3
    max_reroutes_per_step: int = 2
    base_version_score_threshold: int = 20

    @field_validator("fault_injection", mode="before")
    @classmethod
    def _normalise_fault(cls, value: Any) -> Any:
        """Accept ``affected_attempts`` as 1, [1] or [] (= every attempt)."""
        if not value:
            return None
        value = dict(value)
        raw = value.get("affected_attempts")
        if raw is None:
            value["affected_attempts"] = []
        elif isinstance(raw, int):
            value["affected_attempts"] = [raw]
        else:
            value["affected_attempts"] = [int(a) for a in raw]
        return value
