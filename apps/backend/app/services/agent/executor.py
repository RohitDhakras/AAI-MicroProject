"""Executor component for the Career Agent.

Runs one plan step by calling the matching tool.  It is also the single place
where *simulated* faults are injected for the demo (only when the backend runs
with AGENT_FAULT_INJECTION_ENABLED=true).  Every injected fault is flagged
``simulated=True`` so it can never be mistaken for a real failure.
"""

import asyncio
import json
import traceback
from typing import Any

from app.core.config import get_settings
from app.services.agent import tools
from app.services.agent.schemas import AgentStep, ExecutionOutcome, RunContext

ALLOWED_TOOLS = frozenset({
    "parse_jd", "score_candidate_versions", "select_base_version", "ingest_resume",
    "tailor_resume", "apply_suggestions", "verify_match",
})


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
        # Guardrail: only the seven known tools can ever be called
        tool_func = getattr(tools, step.tool, None) if step.tool in ALLOWED_TOOLS else None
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

        settings = get_settings()
        if settings.AGENT_TOOL_TRANSPORT == "mcp":
            return await Executor._run_via_mcp(step, ctx, settings.AGENT_TOOL_TIMEOUT_SECONDS)

        try:
            data = await asyncio.wait_for(tool_func(ctx), timeout=settings.AGENT_TOOL_TIMEOUT_SECONDS)
            return Executor._success(data)
        except TimeoutError:
            await Executor._rollback(ctx)
            return ExecutionOutcome(ok=False, error_code="tool_timeout", transient=True,
                                    data={"error": f"{step.tool} took longer than {settings.AGENT_TOOL_TIMEOUT_SECONDS}s"})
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
    def _success(data: dict[str, Any], via: str | None = None) -> ExecutionOutcome:
        data = dict(data or {})
        artifacts: list[str] = []
        if data.get("new_version_id"):
            artifacts.append(str(data["new_version_id"]))
        if via and data:
            data["_via"] = via
        return ExecutionOutcome(
            ok=True,
            data=data,
            artifacts_created=artifacts,
            simulated=bool(data.get("simulated_fault")),
        )

    @staticmethod
    async def _run_via_mcp(step: AgentStep, ctx: RunContext, timeout: int) -> ExecutionOutcome:
        """Call the tool on the ResumeForge MCP server; the run's working memory travels with the call."""
        from app.mcp_server.client import MCPToolError, call_tool

        # free the agent's own session first, so locks taken by the tool cannot wait on it
        if ctx.db is not None:
            try:
                await ctx.db.commit()
            except Exception:  # noqa: BLE001
                await Executor._rollback(ctx)
        artifacts = json.loads(json.dumps(ctx.artifacts, default=str))
        try:
            reply = await call_tool(step.tool, {"run_id": ctx.run_id, "artifacts": artifacts}, timeout=timeout)
        except TimeoutError:
            return ExecutionOutcome(ok=False, error_code="tool_timeout", transient=True,
                                    data={"error": f"{step.tool} took longer than {timeout}s (via MCP)"})
        except MCPToolError as exc:
            return ExecutionOutcome(ok=False, error_code="mcp_unavailable", transient=True,
                                    data={"error": str(exc)[:500]})
        if reply.get("error"):
            code = reply["error"] if reply["error"] in ("invalid_input", "execution_exception") else "mcp_refused"
            return ExecutionOutcome(ok=False, error_code=code, transient=code == "execution_exception",
                                    data={"error": reply.get("message", ""), "via": "mcp"})
        # the server returns the updated working memory: take it over in place
        ctx.artifacts.clear()
        ctx.artifacts.update(reply.get("artifacts") or {})
        return Executor._success(reply.get("data") or {}, via="mcp")

    @staticmethod
    async def _rollback(ctx: RunContext) -> None:
        """Leave the session usable after a failed tool call."""
        if ctx.db is not None:
            try:
                await ctx.db.rollback()
            except Exception:  # noqa: BLE001
                pass
