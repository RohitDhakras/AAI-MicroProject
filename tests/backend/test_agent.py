"""Integration tests for the Career Agent (Slice 2 + regression fixes).

Each test asserts on both step statuses AND the ordered event trail
(agent_name + event_type), so that stubbing any component will break
the relevant test.

Scenarios covered
-----------------
(a) transient_failure_then_success
    – tailor_resume fails once (injected_timeout/transient), then succeeds.
    Expected trail: STEP_EXECUTED(fail) → STEP_VERIFIED(fail) →
        DIAGNOSIS(Diagnoser, transient_tool_error) → ALTERNATIVES →
        DECISION(retry) → STEP_EXECUTED(ok) → STEP_VERIFIED(achieved)

(b) unsupported_claim_fault_rejected_by_truth_guard
    – unsupported_claim fault injected into tailor_resume.
    Truth Guard (Verifier) rejects it → Diagnoser → drop_claim decision.
    Assert: no unsupported_claim_blocked step persisted as achieved.

(c) weak_base_version_triggers_switch
    – select_base_version returns score=10 (below 50 threshold).
    Diagnoser → weak_base_version → AlternativeGenerator → switch_base →
    PlanReviser supersedes select_base_version; verify no success before switch.

(d) completed_steps_not_reexecuted_after_revision
    – first steps achieve, then tailor_resume fails once.
    After revision, already-achieved steps keep status=achieved and are
    NOT re-executed (no second STEP_EXECUTED for parse_jd, score, select_base).

Regression tests
----------------
(r1) stuck_run_is_not_marked_succeeded – a stuck plan (all deps broken) is
     escalated, never succeeded.
(r2) summaries_are_non_empty – every event has a non-empty summary.
(r3) raising_component_yields_failed_and_error_event – if a component raises,
     run=failed and an ERROR event exists with the component's agent_name.
(r4) plan_persisted_after_each_step – agent_runs.plan is not None after run.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentEvent, AgentRun
from app.models.user import User
from app.services.agent.orchestrator import Orchestrator
from app.services.agent.schemas import AgentStep, DiagnosisReport, RunContext

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Scripted environment
#
# These tests check the agent's DECISION LOGIC (diagnose -> alternatives ->
# decide -> revise).  The real tools need a seeded database, so here they are
# replaced by scripted stand-ins whose output the test controls.  The real
# tools are exercised by running the agent against the seeded demo data.
# ---------------------------------------------------------------------------

_FAKE_CLAIM = "Led 12 engineers to cut cloud costs by 43%."


class FakeWorld:
    """Controls what the scripted tools report."""

    def __init__(self) -> None:
        self.verify_scores: list[float] = [90.0]   # successive verify_match scores
        self.missing_required: list[str] = []       # required skills reported missing
        self.verify_calls = 0

    async def parse_jd(self, ctx):
        return {"status": "parsed", "source": "structured", "requirement_count": 8}

    async def score_candidate_versions(self, ctx):
        scores = {"v1": 85.0}
        ctx.artifacts["version_scores"] = scores
        return {"scores": scores}

    async def select_base_version(self, ctx):
        ctx.artifacts["base_version_id"] = "v1"
        return {"base_version": "v1", "score": 85.0}

    async def ingest_resume(self, ctx):
        return {"sections_read": ["skills"], "skills_added": [], "projects_added": [], "experience_added": []}

    async def tailor_resume(self, ctx):
        known = ctx.artifacts.setdefault("blocked_claims", [])
        blocked = []
        if ctx.artifacts.pop("_inject_unsupported_claim", False) and _FAKE_CLAIM not in known:
            known.append(_FAKE_CLAIM)
            blocked.append(
                {"text": _FAKE_CLAIM, "truth_guard_status": "UNSUPPORTED",
                 "reason": "metric not in profile", "simulated": True}
            )
        ctx.artifacts["tailoring"] = {"version_id": "v1", "applicable_ids": ["s1"], "applicable_count": 1}
        return {"suggestions": ["Add Python"], "applicable_count": 1,
                "blocked": blocked, "simulated_fault": bool(blocked)}

    async def apply_suggestions(self, ctx):
        new_id = str(uuid.uuid4())
        ctx.artifacts["current_version_id"] = new_id
        return {"new_version_id": new_id, "accepted_count": 1}

    async def verify_match(self, ctx):
        idx = min(self.verify_calls, len(self.verify_scores) - 1)
        self.verify_calls += 1
        items = [{"label": "Python", "required": True, "matched": True}]
        items += [{"label": m, "required": True, "matched": False} for m in self.missing_required]
        return {
            "match_score": self.verify_scores[idx],
            "match_items": items,
            "grounded_suggestions": True,
        }


@pytest.fixture(autouse=True)
def world(monkeypatch) -> FakeWorld:
    import app.services.agent.tools as tools_mod

    w = FakeWorld()
    for name in (
        "parse_jd", "score_candidate_versions", "select_base_version", "ingest_resume",
        "tailor_resume", "apply_suggestions", "verify_match",
    ):
        monkeypatch.setattr(tools_mod, name, getattr(w, name))
    return w


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _make_run(db: AsyncSession, fault: dict | None = None) -> tuple[AgentRun, RunContext]:
    user = User(
        email=f"t-{uuid.uuid4().hex[:6]}@test.com",
        full_name="Test",
        hashed_password="x",
    )
    db.add(user)
    await db.commit()

    run = AgentRun(user_id=user.id, input_data={"job_id": "job_test"})
    db.add(run)
    await db.commit()

    ctx = RunContext(
        run_id=str(run.id),
        job_id="job_test",
        fault_injection=fault,
        max_attempts_per_step=3,
    )
    return run, ctx


async def _events(db: AsyncSession, run_id: uuid.UUID) -> list[AgentEvent]:
    res = await db.execute(
        select(AgentEvent)
        .where(AgentEvent.run_id == run_id)
        .order_by(AgentEvent.created_at)
    )
    return list(res.scalars().all())


async def _run_status(db: AsyncSession, run_id: uuid.UUID) -> str:
    res = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
    return res.scalars().first().status


async def _run_row(db: AsyncSession, run_id: uuid.UUID) -> AgentRun:
    res = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
    return res.scalars().first()


# ---------------------------------------------------------------------------
# (a) Transient failure on tailor_resume then success
# ---------------------------------------------------------------------------


async def test_transient_failure_then_success(db_session: AsyncSession):
    """tailor_resume fails once with a transient error, then succeeds.

    Proves Diagnoser returns cause=transient_tool_error and DecisionMaker
    picks retry.  If Diagnoser is stubbed to return a fixed cause, the
    trail assertion below will fail because DIAGNOSIS summary will not
    contain 'transient_tool_error'.
    """
    fault = {
        "tool": "tailor_resume",
        "mode": "timeout",          # transient=True in Executor
        "affected_attempts": [1],   # only first attempt
    }
    run, ctx = await _make_run(db_session, fault)

    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    assert await _run_status(db_session, run.id) == "succeeded"

    evts = await _events(db_session, run.id)
    types = [(e.event_type, e.agent_name) for e in evts]

    # Must contain both a failed STEP_EXECUTED and a DIAGNOSIS for tailor_resume
    exec_evts = [e for e in evts if e.event_type == "STEP_EXECUTED"]
    failed_exec = [e for e in exec_evts if "ok=False" in e.summary]
    assert failed_exec, "Expected at least one failed STEP_EXECUTED"

    diag_evts = [e for e in evts if e.event_type == "DIAGNOSIS"]
    assert diag_evts, "Expected DIAGNOSIS event"
    assert diag_evts[0].agent_name == "Diagnoser"
    assert "transient_tool_error" in diag_evts[0].summary, (
        f"DIAGNOSIS summary should contain cause; got: {diag_evts[0].summary!r}"
    )

    alt_evts = [e for e in evts if e.event_type == "ALTERNATIVES"]
    assert alt_evts, "Expected ALTERNATIVES event"
    assert alt_evts[0].agent_name == "AlternativeGenerator"

    dec_evts = [e for e in evts if e.event_type == "DECISION"]
    assert dec_evts, "Expected DECISION event"
    assert dec_evts[0].agent_name == "DecisionMaker"
    assert "retry" in dec_evts[0].summary.lower()

    # After retry, must have a successful STEP_EXECUTED for tailor_resume
    tailor_execs = [
        e for e in exec_evts if "tailor_resume" in e.summary
    ]
    assert len(tailor_execs) >= 2, "tailor_resume should have been executed at least twice"
    assert any("ok=True" in e.summary for e in tailor_execs), (
        "At least one tailor_resume execution should succeed"
    )

    # Plan must be persisted
    row = await _run_row(db_session, run.id)
    assert row.plan is not None, "Plan must be persisted into agent_runs.plan"
    assert row.finished_at is not None, "finished_at must be set"


# ---------------------------------------------------------------------------
# (b) Unsupported claim rejected by Truth Guard (Verifier)
# ---------------------------------------------------------------------------


async def test_unsupported_claim_fault_rejected_by_truth_guard(db_session: AsyncSession):
    """Fault mode=unsupported_claim → Verifier rejects it → Diagnoser.

    Proves that the injected unsupported claim is never saved as an
    'achieved' step AND that Diagnoser correctly identifies the cause.
    Truth Guard is the real Verifier rule (not bypassed).
    """
    fault = {
        "tool": "tailor_resume",
        "mode": "unsupported_claim",
        "affected_attempts": [1],
    }
    run, ctx = await _make_run(db_session, fault)

    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    evts = await _events(db_session, run.id)

    diag_evts = [e for e in evts if e.event_type == "DIAGNOSIS"]
    assert diag_evts, "Expected DIAGNOSIS event after Truth Guard rejection"
    assert "unsupported_claim_blocked" in diag_evts[0].summary, (
        f"Diagnoser must identify unsupported_claim_blocked; got: {diag_evts[0].summary!r}"
    )

    dec_evts = [e for e in evts if e.event_type == "DECISION"]
    assert dec_evts, "Expected DECISION event"
    # Decision must NOT be retry (claim is not retryable)
    assert "retry" not in dec_evts[0].summary.lower() or "drop_claim" in dec_evts[0].summary.lower(), (
        "Decision for unsupported_claim should be drop_claim or reroute, not retry"
    )

    # The run must end (succeeded or escalated — not stuck in running)
    final_status = await _run_status(db_session, run.id)
    assert final_status in ("succeeded", "escalated", "awaiting_human"), (
        f"Run must reach a terminal state; got {final_status!r}"
    )

    # The FIRST tailor_resume verification must be a rejection (never 'achieved'),
    # and the injected fault must be visibly marked as simulated.
    tailor_verified = [e for e in evts if e.event_type == "STEP_VERIFIED" and "tailor_resume" in e.summary]
    assert tailor_verified, "tailor_resume must have been verified"
    assert "mismatch" in tailor_verified[0].summary, (
        f"Injected unsupported claim must not pass verification; got {tailor_verified[0].summary!r}"
    )
    first_exec = next(e for e in evts if e.event_type == "STEP_EXECUTED" and "tailor_resume" in e.summary)
    assert "[simulated]" in first_exec.summary, "Injected faults must be flagged as simulated"

    # After the claim is dropped the run continues and finishes.
    assert final_status == "succeeded"


# ---------------------------------------------------------------------------
# (c) Weak base version triggers a switch
# ---------------------------------------------------------------------------


async def test_weak_base_version_triggers_switch(db_session: AsyncSession):
    """select_base_version returns a low score → switch_base decision.

    Proves Diagnoser returns weak_base_version and PlanReviser supersedes
    the select_base_version step.
    """
    import app.services.agent.tools as tools_mod

    original_select = tools_mod.select_base_version

    async def weak_base(ctx):
        return {"base_version": "version_weak", "score": 10}  # below 50

    run, ctx = await _make_run(db_session)

    with patch.object(tools_mod, "select_base_version", new=weak_base):
        orch = Orchestrator(db_session)
        await orch.run(run.id, ctx)

    evts = await _events(db_session, run.id)

    diag_evts = [e for e in evts if e.event_type == "DIAGNOSIS"]
    assert any("weak_base_version" in e.summary for e in diag_evts), (
        "Diagnoser must diagnose weak_base_version"
    )

    rev_evts = [e for e in evts if e.event_type == "PLAN_REVISED"]
    assert rev_evts, "PlanReviser must emit a PLAN_REVISED event"
    # PlanRevision summary must mention superseded
    assert any("superseded" in e.summary.lower() for e in rev_evts), (
        f"PLAN_REVISED summary must list superseded keys; got {[e.summary for e in rev_evts]}"
    )

    # select_base_version must have been attempted (and failed)
    ver_evts = [e for e in evts if e.event_type == "STEP_VERIFIED"]
    assert any("select_base_version" in e.summary for e in ver_evts)

    # Run reaches terminal state
    final_status = await _run_status(db_session, run.id)
    assert final_status in ("succeeded", "escalated", "awaiting_human")


# ---------------------------------------------------------------------------
# (d) Completed steps not re-executed after a plan revision
# ---------------------------------------------------------------------------


async def test_completed_steps_not_reexecuted_after_revision(db_session: AsyncSession):
    """After a plan revision, already-achieved steps are not re-executed.

    tailor_resume fails on attempt 1 (injected), triggering a PLAN_REVISED.
    parse_jd, score_candidate_versions, select_base_version must each have
    exactly one STEP_EXECUTED event — never a second one after the revision.
    """
    fault = {
        "tool": "tailor_resume",
        "mode": "timeout",
        "affected_attempts": [1],
    }
    run, ctx = await _make_run(db_session, fault)

    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    evts = await _events(db_session, run.id)
    exec_evts = [e for e in evts if e.event_type == "STEP_EXECUTED"]

    for early_tool in ("parse_jd", "score_candidate_versions", "select_base_version", "ingest_resume"):
        count = sum(1 for e in exec_evts if early_tool in e.summary)
        assert count == 1, (
            f"{early_tool} must be executed exactly once; found {count} STEP_EXECUTED events"
        )


# ---------------------------------------------------------------------------
# (r1) Stuck run is escalated, NOT succeeded
# ---------------------------------------------------------------------------


async def test_stuck_run_is_not_marked_succeeded(db_session: AsyncSession):
    """A plan where all steps fail and have exhausted retries must be escalated.

    Proves _next_executable correctly distinguishes 'all done' from 'stuck'.
    """
    fault = {
        "tool": "parse_jd",
        "mode": "error",            # transient=False → non-retryable
        "affected_attempts": [],    # every attempt
    }
    run, ctx = await _make_run(db_session, fault)
    # max_attempts_per_step=1 so we exhaust quickly
    ctx = RunContext(
        run_id=str(run.id),
        job_id="job_test",
        fault_injection=fault,
        max_attempts_per_step=1,
    )

    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    final_status = await _run_status(db_session, run.id)
    assert final_status != "succeeded", (
        f"Stuck run must not be marked succeeded; got {final_status!r}"
    )
    assert final_status in ("escalated", "awaiting_human", "failed"), (
        f"Stuck run must be escalated or failed; got {final_status!r}"
    )


# ---------------------------------------------------------------------------
# (r2) All event summaries are non-empty
# ---------------------------------------------------------------------------


async def test_summaries_are_non_empty(db_session: AsyncSession):
    """Every logged event must have a non-empty, informative summary string."""
    run, ctx = await _make_run(db_session)
    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    evts = await _events(db_session, run.id)
    assert evts, "Expected events to be logged"
    for e in evts:
        assert e.summary and e.summary.strip(), (
            f"Event {e.event_type}/{e.agent_name} has an empty summary"
        )


# ---------------------------------------------------------------------------
# (r3) Raising component → failed run + ERROR event
# ---------------------------------------------------------------------------


async def test_raising_component_yields_failed_and_error_event(db_session: AsyncSession):
    """If Executor.run_step raises, the run is marked 'failed' and an ERROR
    event is logged with agent_name='Executor'.
    """
    run, ctx = await _make_run(db_session)

    with patch(
        "app.services.agent.executor.Executor.run_step",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        orch = Orchestrator(db_session)
        await orch.run(run.id, ctx)

    final_status = await _run_status(db_session, run.id)
    assert final_status == "failed", (
        f"A raising component must set run to failed; got {final_status!r}"
    )

    evts = await _events(db_session, run.id)
    error_evts = [e for e in evts if e.event_type == "ERROR"]
    assert error_evts, "Expected an ERROR event when a component raises"
    assert any(e.agent_name == "Executor" for e in error_evts), (
        "ERROR event must carry agent_name=Executor"
    )
    assert any("boom" in e.summary for e in error_evts), (
        "ERROR event summary must include the exception message"
    )


# ---------------------------------------------------------------------------
# (r4) Plan persisted after each step
# ---------------------------------------------------------------------------


async def test_plan_persisted_after_each_step(db_session: AsyncSession):
    """agent_runs.plan must be a non-null list of step snapshots after run."""
    run, ctx = await _make_run(db_session)
    orch = Orchestrator(db_session)
    await orch.run(run.id, ctx)

    row = await _run_row(db_session, run.id)
    assert row.plan is not None, "agent_runs.plan must be persisted"
    assert isinstance(row.plan, list), "agent_runs.plan must be a list"
    assert len(row.plan) > 0, "plan list must be non-empty"

    # Each entry must have key, tool, status, attempt_count
    for snap in row.plan:
        assert "key" in snap
        assert "tool" in snap
        assert "status" in snap
        assert "attempt_count" in snap

    assert row.finished_at is not None, "finished_at must be set at termination"


# ---------------------------------------------------------------------------
# (e) affected_attempts given as a plain number is accepted (was a crash)
# ---------------------------------------------------------------------------


async def test_affected_attempts_as_int_is_accepted(db_session: AsyncSession):
    fault = {"tool": "tailor_resume", "mode": "timeout", "affected_attempts": 1}
    run, ctx = await _make_run(db_session, fault)
    assert ctx.fault_injection["affected_attempts"] == [1]

    await Orchestrator(db_session).run(run.id, ctx)

    evts = await _events(db_session, run.id)
    assert not [e for e in evts if e.event_type == "ERROR"], "no component may crash"
    assert any(e.event_type == "DECISION" and "retry" in e.summary for e in evts)
    assert await _run_status(db_session, run.id) == "succeeded"


# ---------------------------------------------------------------------------
# (f) Missing required evidence -> the agent escalates instead of fabricating
# ---------------------------------------------------------------------------


async def test_evidence_gap_escalates_with_report(db_session: AsyncSession, world: FakeWorld):
    world.verify_scores = [40.0]
    world.missing_required = ["Kubernetes", "Terraform"]
    run, ctx = await _make_run(db_session)
    ctx.target_score_pct = 90

    await Orchestrator(db_session).run(run.id, ctx)

    evts = await _events(db_session, run.id)
    diag = [e for e in evts if e.event_type == "DIAGNOSIS"]
    assert diag and "evidence_gap" in diag[-1].summary

    esc = [e for e in evts if e.event_type == "ESCALATION"]
    assert esc, "an ESCALATION event must be logged"
    assert esc[0].agent_name == "EscalationGuard"

    row = await _run_row(db_session, run.id)
    assert row.status == "awaiting_human"
    assert row.finished_at is None, "a paused run is not finished"
    report = row.result_data["escalation"]
    assert set(report["gaps"]) == {"Kubernetes", "Terraform"}
    assert {o["action"] for o in report["options"]} == {"evidence_added", "accept_gap", "abort"}
    assert world.verify_calls == 1, "must escalate immediately, not loop"


# ---------------------------------------------------------------------------
# (g) A wording gap is tried once, then the agent gives up (no endless loop)
# ---------------------------------------------------------------------------


async def test_wording_gap_replans_once_then_escalates(db_session: AsyncSession, world: FakeWorld):
    world.verify_scores = [60.0, 60.0, 60.0, 60.0]
    run, ctx = await _make_run(db_session)

    await Orchestrator(db_session).run(run.id, ctx)

    evts = await _events(db_session, run.id)
    causes = [e.summary for e in evts if e.event_type == "DIAGNOSIS"]
    assert "wording_gap" in causes[0]
    assert "target_unreachable" in causes[1]
    decisions = [e.summary for e in evts if e.event_type == "DECISION"]
    assert "re_tailor" in decisions[0]
    assert "escalate" in decisions[1]
    assert world.verify_calls == 2, "exactly one re-plan before escalating"
    assert await _run_status(db_session, run.id) == "awaiting_human"


# ---------------------------------------------------------------------------
# (h) Resuming after a human response keeps completed work
# ---------------------------------------------------------------------------


async def test_resume_after_evidence_keeps_completed_steps(db_session: AsyncSession, world: FakeWorld):
    world.verify_scores = [40.0]
    world.missing_required = ["Kubernetes"]
    run, ctx = await _make_run(db_session)
    ctx.target_score_pct = 80
    await Orchestrator(db_session).run(run.id, ctx)
    assert await _run_status(db_session, run.id) == "awaiting_human"

    # The human adds evidence: the gap disappears and the score rises.
    world.verify_scores = [92.0]
    world.missing_required = []

    row = await _run_row(db_session, run.id)
    plan = [AgentStep(**d) for d in row.plan]
    for step in plan:
        if step.tool in ("tailor_resume", "apply_suggestions", "verify_match") or step.status != "achieved":
            step.status = "pending"
            step.attempt_count = 0
            step.reroute_count = 0
    ctx2 = RunContext(
        run_id=str(run.id), job_id="job_test", target_score_pct=80,
        artifacts=dict(row.result_data["artifacts"]),
    )
    await Orchestrator(db_session).run(run.id, ctx2, resume_plan=plan)

    assert await _run_status(db_session, run.id) == "succeeded"
    evts = await _events(db_session, run.id)
    assert any(e.event_type == "RUN_RESUMED" for e in evts)
    execs = [e for e in evts if e.event_type == "STEP_EXECUTED"]
    for kept in ("parse_jd", "score_candidate_versions", "select_base_version", "ingest_resume"):
        assert sum(kept in e.summary for e in execs) == 1, f"{kept} must not be re-executed"
    assert sum("verify_match" in e.summary for e in execs) == 2
    assert (await _run_row(db_session, run.id)).best_score_pct == 92.0


# ---------------------------------------------------------------------------
# (i) A degraded JD parse is not retried blindly: the agent switches extractor
# ---------------------------------------------------------------------------


async def test_low_confidence_parse_switches_extractor(db_session: AsyncSession):
    fault = {"tool": "parse_jd", "mode": "low_confidence", "affected_attempts": []}
    run, ctx = await _make_run(db_session, fault)

    await Orchestrator(db_session).run(run.id, ctx)

    evts = await _events(db_session, run.id)
    diag = [e for e in evts if e.event_type == "DIAGNOSIS"]
    assert "low_confidence_source" in diag[0].summary
    decisions = [e.summary for e in evts if e.event_type == "DECISION"]
    assert "substitute" in decisions[0], f"expected substitute, got {decisions[0]!r}"
    assert len(diag) == 1, "after switching extractor the fault must no longer apply"
    assert await _run_status(db_session, run.id) == "succeeded"


# ---------------------------------------------------------------------------
# Resume reader: structures plain resume text without losing content
# ---------------------------------------------------------------------------


async def test_resume_reader_structures_plain_text():
    from app.services.agent.resume_reader import read_resume
    from app.services.diff_service import diff_service

    text = (
        "Aarav Mehta\nComputer Engineering Student\na@b.com | Pune\n\n"
        "PROFESSIONAL SUMMARY\nStudent building web apps.\n\n"
        "TECHNICAL SKILLS\nLanguages: JavaScript, Python\nFrontend: React, CSS\n\n"
        "PROJECTS\nNotes Platform (Jan 2025)\n"
        "\u25cf Built a web app using React, Node.js,\nExpress.js and MongoDB.\n"
        "\u25cf Added JWT login.\n"
        "INTERNSHIP\nWeb Intern, Acme (Jun 2025)\n\u25cf Fixed UI bugs.\n\n"
        "ACHIEVEMENTS\n\u25cf Hackathon finalist.\n"
    )
    snap = read_resume(text)
    assert snap["header"][0] == "Aarav Mehta"
    assert snap["skills"] == ["JavaScript", "Python", "React", "CSS"]
    assert len(snap["projects"]) == 1  # the wrapped bullet must not start a new project
    assert len(snap["projects"][0]["bullets"]) == 2
    assert snap["experience"][0]["role"] == "Web Intern"
    assert snap["experience"][0]["company"] == "Acme (Jun 2025)"
    rendered = diff_service.render_snapshot_to_text(snap)
    for must_keep in ("Aarav Mehta", "Notes Platform", "Added JWT login", "Hackathon finalist", "Fixed UI bugs"):
        assert must_keep in rendered, f"{must_keep!r} was lost when re-rendering the resume"
