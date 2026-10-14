"""Executor component for the Career Agent.

Runs one plan step by calling the matching tool.  It is also the single place
where *simulated* faults are injected for the demo (only when the backend runs
with AGENT_FAULT_INJECTION_ENABLED=true).  Every injected fault is flagged
``simulated=True`` so it can never be mistaken for a real failure.
"""

import traceback
from typing import Any

from app.services.agent import tools
from app.services.agent.schemas import AgentStep, ExecutionOutcome, RunContext


class Executor:
    """Executes an individual plan step by calling the appropriate tool."""

    @staticmethod
    def _active_fault(step: AgentStep, ctx: RunContext) -> dict[str, Any] | None:
        """Return the fault config if it targets this step on this attempt."""
        fault = ctx.fault_injection
        if not fault or fault.get("tool") != step.tool:
            return None
        raw = fault.get("affected_attempts")
        if raw is None:
            attempts: list[int] = []
        elif isinstance(raw, int):
            attempts = [raw]
        else:
            attempts = [int(a) for a in raw]
        # empty list means "every attempt"
        if attempts and step.attempt_count not in attempts:
            return None
        # "low_confidence" simulates the LLM extractor degrading.  Once the agent
        # has rerouted parse_jd to the deterministic extractor (reroute_count > 0)
        # that fault no longer applies - the LLM is no longer in the path.
        if fault.get("mode") == "low_confidence" and step.reroute_count > 0:
            return None
        return fault

    @staticmethod
    async def run_step(step: AgentStep, ctx: RunContext) -> ExecutionOutcome:
        """Run the tool for a step, applying fault injection when configured."""
        tool_func = getattr(tools, step.tool, None)
        if tool_func is None:
            return ExecutionOutcome(ok=False, error_code="tool_not_found")

        fault = Executor._active_fault(step, ctx)
        ctx.artifacts.pop("_inject_unsupported_claim", None)
        if fault:
            mode = fault.get("mode")
            if mode == "error":
                return ExecutionOutcome(
                    ok=False, error_code="injected_error", transient=False, simulated=True
                )
            if mode == "timeout":
                return ExecutionOutcome(
                    ok=False, error_code="injected_timeout", transient=True, simulated=True
                )
            if mode == "empty":
                return ExecutionOutcome(ok=True, data={}, simulated=True)
            if mode == "low_confidence":
                return ExecutionOutcome(
                    ok=True,
                    data={"status": "parsed", "source": "llm_fallback", "confidence": 0.2},
                    simulated=True,
                )
            if mode == "unsupported_claim" and step.tool == "tailor_resume":
                # Not short-circuited: the tool adds a fabricated claim and the
                # REAL Truth Guard decides whether to block it.
                ctx.artifacts["_inject_unsupported_claim"] = True

        try:
            data = await tool_func(ctx)
            artifacts: list[str] = []
            if data.get("new_version_id"):
                artifacts.append(str(data["new_version_id"]))
            return ExecutionOutcome(
                ok=True,
                data=data,
                artifacts_created=artifacts,
                simulated=bool(data.get("simulated_fault")),
            )
        except ValueError as exc:
            await Executor._rollback(ctx)
            return ExecutionOutcome(
                ok=False,
                error_code="invalid_input",
                transient=False,
                data={"error": str(exc)},
            )
        except Exception as exc:  # noqa: BLE001 - tool failures become data, not crashes
            await Executor._rollback(ctx)
            return ExecutionOutcome(
                ok=False,
                error_code="execution_exception",
                transient=True,
                data={"error": str(exc), "traceback": traceback.format_exc()},
            )

    @staticmethod
    async def _rollback(ctx: RunContext) -> None:
        """Leave the session usable after a failed tool call."""
        if ctx.db is not None:
            try:
                await ctx.db.rollback()
            except Exception:  # noqa: BLE001
                pass
