"""Planner component for the Career Agent."""

from app.services.agent.schemas import AgentStep, RunContext

class Planner:
    """Builds the initial sequence of steps for the agent to execute."""

    @staticmethod
    def build_plan(ctx: RunContext) -> list[AgentStep]:
        """Generate the standard ordered plan for resume tailoring.
        
        Args:
            ctx: The execution context containing the run goals.
            
        Returns:
            A list of AgentStep objects representing the plan.
        """
        return [
            AgentStep(
                key="step_parse_jd",
                tool="parse_jd",
                success_criteria="Requirements extracted without silent fallback",
            ),
            AgentStep(
                key="step_score_candidate_versions",
                tool="score_candidate_versions",
                depends_on=["step_parse_jd"],
                success_criteria="At least one candidate version scored against the JD",
            ),
            AgentStep(
                key="step_select_base_version",
                tool="select_base_version",
                depends_on=["step_score_candidate_versions"],
                success_criteria="Base version selected",
            ),
            AgentStep(
                key="step_ingest_resume",
                tool="ingest_resume",
                depends_on=["step_select_base_version"],
                success_criteria="Resume read and its facts added to the profile",
            ),
            AgentStep(
                key="step_tailor_resume",
                tool="tailor_resume",
                depends_on=["step_ingest_resume"],
                success_criteria="At least one grounded suggestion generated",
            ),
            AgentStep(
                key="step_apply_suggestions",
                tool="apply_suggestions",
                depends_on=["step_tailor_resume"],
                success_criteria="New resume version created",
            ),
            AgentStep(
                key="step_verify_match",
                tool="verify_match",
                depends_on=["step_apply_suggestions"],
                success_criteria=f"Match score reaches target of {ctx.target_score_pct}%",
            ),
        ]
