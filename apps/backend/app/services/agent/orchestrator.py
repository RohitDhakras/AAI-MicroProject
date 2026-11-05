"""Orchestrator component for the Career Agent.

Responsibility:
    Drive the agent loop.  Orchestrator ONLY loops, calls _invoke, and updates
    the DB run status.  ALL decision logic lives in the components.

Loop contract:
    1. Set run status = "running".
    2. Planner builds the plan; persist plan snapshot.
    3. Each iteration: pick the next executable step (pending + deps satisfied).
       - All terminal (achieved/superseded) → succeeded.
       - Nothing executable but non-terminal steps exist → escalated (stuck).
    4. Execute → Verify → (on failure) Diagnose → Alternatives → Decide → Revise.
       After every step: persist plan snapshot to agent_runs.plan.
    5. decision=escalate → terminal; iteration cap → escalated.
    6. On any unhandled component exception: log ERROR event, set failed, stop.
    7. Terminal: set finished_at, best_score_pct, applied_resume_version_id.
"""

from __future__ import annotations

import inspect
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Callable

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.agent import AgentRun
from app.services.agent.alternative_generator import AlternativeGenerator
from app.services.agent.decision_maker import DecisionMaker
from app.services.agent.diagnoser import Diagnoser
from app.services.agent.escalation_guard import EscalationGuard
from app.services.agent.executor import Executor
from app.services.agent.plan_reviser import PlanReviser
from app.services.agent.planner import Planner
from app.services.agent.schemas import (
    AgentStep,
    Decision,
    DiagnosisReport,
    ExecutionOutcome,
    PlanRevision,
    RunContext,
    VerificationVerdict,
)
from app.services.agent.trail_logger import TrailLogger
from app.services.agent.verifier import Verifier


class Orchestrator:
    """Drives the agent loop; contains NO decision logic of its own.

    All intelligence lives in the components called through _invoke.
    Caps (max_iterations, max_attempts_per_step) are read from settings.
    """

    def __init__(self, db_session: AsyncSession) -> None:
        self.db = db_session
        s = get_settings()
        self.max_iterations: int = s.AGENT_MAX_ITERATIONS
        self.max_attempts_per_step: int = s.AGENT_MAX_ATTEMPTS_PER_STEP
        self._plan_revision: int = 1
        self._ctx: RunContext | None = None
        self._escalation: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # _invoke: ONLY gateway to component calls
    # ------------------------------------------------------------------

    async def _invoke(
        self,
        run_id: uuid.UUID,
        component_class: Any,
        method_name: str,
        event_type: str,
        summary_fn: str | Callable[[Any], str],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Call a component method, build the summary from the result, and log.

        Args:
            run_id:        The active run UUID.
            component_class: The class whose static/class method to call.
            method_name:   Name of the method to call.
            event_type:    Trail event type string.
            summary_fn:    A static string OR a callable(result) -> str that
                           builds the summary after the result is known.
            *args/**kwargs: Forwarded to the method.

        Returns:
            The component's return value.

        Raises:
            Re-raises nothing — caller wraps the whole step in try/except.
        """
        agent_name = component_class.__name__
        source = component_class.__module__

        method = getattr(component_class, method_name)
        if inspect.iscoroutinefunction(method) or (
            hasattr(method, "__func__")
            and inspect.iscoroutinefunction(method.__func__)
        ):
            result = await method(*args, **kwargs)
        else:
            result = method(*args, **kwargs)

        # Build summary from result
        if callable(summary_fn):
            summary = summary_fn(result)
        else:
            summary = summary_fn

        # Build JSON-serialisable payload
        if hasattr(result, "model_dump"):
            payload: dict[str, Any] = {"result": result.model_dump()}
        elif isinstance(result, list):
            payload = {
                "result": [
                    r.model_dump() if hasattr(r, "model_dump") else r for r in result
                ]
            }
        else:
            payload = {"result": result}

        await TrailLogger.log(
            db=self.db,
            run_id=run_id,
            event_type=event_type,
            agent_name=agent_name,
            source=source,
            summary=summary,
            payload=payload,
        )
        return result

    # ------------------------------------------------------------------
    # run: main loop
    # ------------------------------------------------------------------

    async def run(
        self,
        run_id: uuid.UUID,
        ctx: RunContext,
        resume_plan: list[AgentStep] | None = None,
        resume_note: str = "",
    ) -> None:
        """Execute the agent plan loop for one run.

        When ``resume_plan`` is given (a paused run continuing after a human
        response) the saved plan is reused: steps that were already achieved
        stay achieved and are NOT executed again.
        """

        # ── Initialise ────────────────────────────────────────────────
        self._ctx = ctx
        self._escalation = None
        ctx.db = self.db  # tools use the same session as the trail logger
        await self._patch_run(run_id, status="running", finished_at=None)

        # ── 1. Plan (or resume the saved plan) ────────────────────────
        if resume_plan is not None:
            plan: list[AgentStep] = resume_plan
            self._plan_revision = max((s.plan_revision for s in plan), default=1) + 1
            for s in plan:
                if s.status == "pending":
                    s.plan_revision = self._plan_revision
            await TrailLogger.log(
                db=self.db,
                run_id=run_id,
                event_type="RUN_RESUMED",
                agent_name="Orchestrator",
                source=__name__,
                summary=resume_note or "Run resumed after human response; completed steps kept",
                payload={
                    "kept_steps": [s.key for s in plan if s.status == "achieved"],
                    "pending_steps": [s.key for s in plan if s.status == "pending"],
                },
            )
        else:
            try:
                plan = await self._invoke(
                    run_id,
                    Planner,
                    "build_plan",
                    "PLAN_CREATED",
                    lambda steps: f"Built plan with {len(steps)} steps",
                    ctx,
                )
            except Exception as exc:
                await self._handle_component_error(run_id, Planner, exc)
                await self._terminate(run_id, plan=[], status="failed")
                return

        await self._persist_plan(run_id, plan)

        iteration = 0

        while iteration < self.max_iterations:
            iteration += 1

            # ── Pick next step ─────────────────────────────────────────
            executable, stuck_key = self._next_executable(plan)

            if executable is None:
                if stuck_key:
                    # Non-terminal step with no runnable successor → stuck
                    await TrailLogger.log(
                        db=self.db,
                        run_id=run_id,
                        event_type="ERROR",
                        agent_name="Orchestrator",
                        source=__name__,
                        summary=f"Run stuck: step '{stuck_key}' has no executable successor",
                        payload={"stuck_step": stuck_key},
                    )
                    await self._terminate(run_id, plan, "escalated")
                else:
                    # All steps done → success
                    await self._terminate(run_id, plan, "succeeded")
                return

            step = executable
            step.attempt_count += 1

            try:
                # ── 2a. Execute ───────────────────────────────────────
                outcome: ExecutionOutcome = await self._invoke(
                    run_id,
                    Executor,
                    "run_step",
                    "STEP_EXECUTED",
                    lambda o, _s=step: (
                        f"Executed {_s.tool} (attempt {_s.attempt_count}): "
                        f"ok={o.ok} err={o.error_code or '-'}"
                        + (" via MCP" if (o.data or {}).get("_via") == "mcp" or (o.data or {}).get("via") == "mcp" else "")
                        + (" [simulated]" if o.simulated else "")
                    ),
                    step,
                    ctx,
                )

                # Record applied version when seen
                if outcome.ok and (outcome.data or {}).get("new_version_id"):
                    await self._patch_run(
                        run_id,
                        applied_resume_version_id=str(outcome.data["new_version_id"]),
                    )

                # ── 2b. Verify ────────────────────────────────────────
                verdict: VerificationVerdict = await self._invoke(
                    run_id,
                    Verifier,
                    "verify",
                    "STEP_VERIFIED",
                    lambda v, _s=step: (
                        f"Verified {_s.tool}: {v.status}"
                        + (f" ({'; '.join(v.reasons)})" if v.reasons else "")
                    ),
                    step,
                    outcome,
                    ctx,
                )

            except Exception as exc:
                await self._handle_component_error(run_id, Executor, exc)
                await self._terminate(run_id, plan, "failed")
                return

            step.status = verdict.status

            # Record match score if this was verify_match
            if step.tool == "verify_match" and outcome.ok:
                ms = (outcome.data or {}).get("match_score")
                if ms is not None:
                    await self._patch_run(run_id, best_score_pct=float(ms))

            # Persist snapshot after every step
            await self._persist_plan(run_id, plan)

            if verdict.status == "achieved":
                continue  # happy path

            # ── 2c. Failure branch ────────────────────────────────────
            try:
                diagnosis: DiagnosisReport = await self._invoke(
                    run_id,
                    Diagnoser,
                    "diagnose",
                    "DIAGNOSIS",
                    lambda d, _s=step: (
                        f"Diagnosed {_s.tool}: cause={d.cause} retryable={d.retryable}"
                    ),
                    step,
                    outcome,
                    verdict,
                    ctx,
                )

                alt_set = await self._invoke(
                    run_id,
                    AlternativeGenerator,
                    "generate",
                    "ALTERNATIVES",
                    lambda a, _d=diagnosis: (
                        f"{len(a.alternatives)} option(s) for cause={_d.cause}: "
                        + ", ".join(o.action for o in a.alternatives)
                    ),
                    step,
                    diagnosis,
                    ctx,
                )

                decision: Decision = await self._invoke(
                    run_id,
                    DecisionMaker,
                    "decide",
                    "DECISION",
                    lambda d, _s=step: (
                        f"Decision: {d.action} (attempt {_s.attempt_count}/{self.max_attempts_per_step}) "
                        f"reason={d.reason}"
                    ),
                    step,
                    diagnosis,
                    alt_set,
                    ctx,
                )

                revision: PlanRevision = await self._invoke(
                    run_id,
                    PlanReviser,
                    "revise",
                    "PLAN_REVISED",
                    lambda r: (
                        f"Plan revised to v{r.revision_number}: "
                        f"superseded={r.superseded_keys or []}"
                    ),
                    plan,
                    decision,
                    step,
                    self._plan_revision,
                )
                self._plan_revision = revision.revision_number

            except Exception as exc:
                await self._handle_component_error(run_id, Diagnoser, exc)
                await self._terminate(run_id, plan, "failed")
                return

            # Persist after decision branch too
            await self._persist_plan(run_id, plan)

            if decision.action == "escalate":
                try:
                    self._escalation = await self._invoke(
                        run_id,
                        EscalationGuard,
                        "build_report",
                        "ESCALATION",
                        lambda r: (
                            f"Escalating to human: {r['reason']} "
                            f"(gaps={r['gaps'] or 'none'}, closest={r['closest_score_pct']}, "
                            f"target={r['target_score_pct']})"
                        ),
                        step,
                        diagnosis,
                        decision,
                        ctx,
                    )
                except Exception as exc:  # noqa: BLE001
                    await self._handle_component_error(run_id, EscalationGuard, exc)
                # batch mode: nobody is waiting to answer, so finish with the scores reached
                await self._terminate(run_id, plan, "escalated" if ctx.auto_finish else "awaiting_human")
                return

        # Iteration cap
        await TrailLogger.log(
            db=self.db,
            run_id=run_id,
            event_type="ERROR",
            agent_name="Orchestrator",
            source=__name__,
            summary=f"Iteration cap {self.max_iterations} reached",
            payload={"iterations": iteration},
        )
        await self._terminate(run_id, plan, "escalated")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _next_executable(
        self, plan: list[AgentStep]
    ) -> tuple[AgentStep | None, str | None]:
        """Return (step, None) for the next executable step, or (None, key) if stuck.

        Returns:
            (AgentStep, None)  – step ready to run
            (None, None)       – all steps are in a terminal state (done/superseded)
            (None, stuck_key)  – a non-terminal step exists but none are runnable
        """
        terminal = {"achieved", "superseded"}
        done_keys = {s.key for s in plan if s.status in terminal}
        all_done = all(s.status in terminal for s in plan)

        if all_done:
            return None, None  # succeeded

        # Find first pending step whose deps are all done
        for step in plan:
            if step.status != "pending":
                continue
            if all(dep in done_keys for dep in step.depends_on):
                return step, None

        # Non-terminal steps exist but none are executable → stuck
        stuck = next(
            (s.key for s in plan if s.status not in terminal),
            "unknown",
        )
        return None, stuck

    async def _persist_plan(self, run_id: uuid.UUID, plan: list[AgentStep]) -> None:
        """Write the current plan snapshot to agent_runs.plan."""
        snapshot = [s.model_dump() for s in plan]
        await self._patch_run(run_id, plan=snapshot, result_data=self._state())

    def _state(self) -> dict[str, Any]:
        """JSON-safe working memory + pending escalation, saved with the run."""
        artifacts = self._ctx.artifacts if self._ctx else {}
        artifacts = {k: v for k, v in artifacts.items() if not k.startswith("_")}
        return {
            "artifacts": json.loads(json.dumps(artifacts, default=str)),
            "escalation": self._escalation,
        }

    async def _terminate(
        self,
        run_id: uuid.UUID,
        plan: list[AgentStep],
        status: str,
    ) -> None:
        """Persist the final plan, set terminal status, and record finished_at."""
        snapshot = [s.model_dump() for s in plan]
        values: dict[str, Any] = {"status": status, "plan": snapshot, "result_data": self._state()}
        if status != "awaiting_human":  # a paused run is not finished
            values["finished_at"] = datetime.now(UTC)
        await self._patch_run(run_id, **values)

    async def _patch_run(self, run_id: uuid.UUID, **values: Any) -> None:
        """Update arbitrary columns on AgentRun and commit."""
        await self.db.execute(
            update(AgentRun).where(AgentRun.id == run_id).values(**values)
        )
        await self.db.commit()

    async def _handle_component_error(
        self,
        run_id: uuid.UUID,
        component_class: Any,
        exc: Exception,
    ) -> None:
        """Log an ERROR event when a component raises an unhandled exception."""
        import traceback

        await TrailLogger.log(
            db=self.db,
            run_id=run_id,
            event_type="ERROR",
            agent_name=component_class.__name__,
            source=component_class.__module__,
            summary=f"{component_class.__name__} raised {type(exc).__name__}: {exc}",
            payload={
                "error": str(exc),
                "traceback": traceback.format_exc(),
            },
        )
