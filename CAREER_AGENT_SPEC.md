# Career Agent Layer: Implementation Spec for ResumeForge

> Read this file after `README.md` and `PROJECT_CONTEXT.md`. Where the README and the code disagree, the code wins. PROJECT_CONTEXT.md lists known gaps; respect them.

## 0. How to work

1. **Phase 0 is read-only.** Inspect the repo and write a short findings report (section 9, Phase 0). Do not edit anything until I confirm.
2. Work **one phase at a time**. After each phase: run the backend tests and lint, fix failures, then reply with a summary of 15 lines or fewer (files added, files changed, anything that deviated from this spec) and **stop**.
3. If this spec conflicts with what the code allows, do not improvise silently. Report the conflict and propose the smallest change.
4. Do not invent signatures or behavior of existing code. Read it first.

## 1. Purpose

This is a university mini-project for an Agentic AI course. ResumeForge currently works as fixed pipelines (analyze JD, match, tailor, apply). We are adding a **Career Agent** layer that pursues a goal autonomously: it plans, executes, verifies outcomes, diagnoses why something failed, generates alternatives, decides between retry, reroute and escalate, revises its plan while keeping completed work, logs its reasoning, and escalates when it reaches the limit of its authority.

**Review context:** the team will be asked to point at the code and explain where each responsibility runs. The code must therefore be easy to trace: one class per responsibility, clear names, one readable main loop, and every logged event tagged with the component that produced it.

**Goal the agent pursues:** *"Prepare an application for job J: reach a target match score T using the best available resume version, with only truthful changes, and record the application."*

## 2. Required capabilities (the course's problem statement, condensed)

The agent system must be able to:

- Take a goal and decompose it into an ordered, dependency-aware plan, with a success criterion on each step.
- Execute steps with tools and observe the real outcome.
- Detect when a step fails, returns something unexpected, or a constraint changes.
- Reason about **why** the roadblock happened, not only that it did.
- Generate alternative paths to the same goal.
- Decide whether to retry, reroute, substitute a step, or escalate to a human.
- Preserve progress already made instead of restarting.
- Keep an explainable reasoning trail.
- Recognize the limits of its own authority and escalate genuinely blocked goals.
- Cap retries per step so the orchestrator forces escalation instead of looping.

Advanced features to implement: (1) live failure injection in the demo, (2) reasoning-trail visualization, (3) a retry/reroute/escalate decision panel, (4) a progress-preservation comparison against a naive restart, (5) an authority-boundary test suite. Optional: (6) "explain why you didn't do X" mode over the stored trail. Skip a second domain, but keep the engine domain-neutral so one could be added.

### Component names

| Responsibility | Class name |
|---|---|
| Goal decomposition and planning | `Planner` |
| Execution of plan steps | `Executor` |
| Outcome verification | `Verifier` |
| Roadblock diagnosis | `Diagnoser` |
| Alternative path generation | `AlternativeGenerator` |
| Decision and trade-off evaluation | `DecisionMaker` |
| Plan revision and state preservation | `PlanReviser` |
| Reasoning trail logging | `TrailLogger` |
| Escalation and authority boundary | `EscalationGuard` |
| End-to-end coordination | `Orchestrator` |

**Do not use the strings "PS-24", "agent 1", "agent 2", and so on anywhere in code, comments, UI text, tests, or filenames.** Use the role names above.

## 3. Ground rules

- **Additive only.** Do not change the behavior of existing services, endpoints, or tests unless I ask.
- **Separate layer.** The agent lives in its own package, with its own tables, router, Celery tasks, frontend routes, and tests. Existing modules must never import from the agent package. Touch existing files only to register the router, tasks, settings, and nav, or for minimal hooks I approve explicitly.
- Wrap existing services as tools; do not duplicate their logic.
- Keep async SQLAlchemy patterns; `selectinload` before touching relationships.
- Every query is scoped by `user_id`. New endpoints use the same `get_current_user_id` dependency that the profile and resume endpoints use. Do **not** copy the `DEFAULT_USER_ID` pattern. Do **not** change the frontend API client's auth behavior (see section 10, risk 1).
- Schema changes: ORM model plus a **new** Alembic revision after the current head. Never use `create_all`.
- Resume versions are immutable snapshots. Create new versions; never mutate or auto-activate existing ones.
- Never weaken or bypass Truth Guard.
- No silent exception swallowing; surface errors.
- No new dependencies without asking.
- Python 3.11, Pydantic v2, ruff clean, tests under `tests/backend`, follow existing conventions.

## 4. Key design decisions

1. **Diagnosis and decisions are rule-based**, driven by structured signals (match-item statuses and evidence, Truth Guard results, tool error types). The only working LLM is Ollama (`llama3.1:8b`); OpenAI and Gemini providers are placeholders that raise `NotImplementedError`.
2. **LLM use is optional and bounded.** `Diagnoser` and `AlternativeGenerator` may ask the existing LLM provider to explain and rank the rule-generated candidates as validated JSON. If the call fails or returns invalid output, fall back to the rule-based result and record that the fallback was used. The LLM must never introduce a cause or an action the rules didn't produce. Controlled by a setting, default off.
3. **Failures are injected for the demo, and honestly labeled.** Every injected fault is marked `simulated` in the trail and in the UI.
4. **Auth stays as-is** (default-user behavior); the agent follows the same convention as profile and resume routes.
5. **Domain-neutral engine, domain-specific rules.** Generic classes (registry, loop, plan state, trail) are separate from ResumeForge-specific rules (plan template, diagnosis rules, authority limits).

## 5. Architecture

### 5.1 Package layout (proposed; adapt to repo conventions)

```
services/agent/            generic engine + ResumeForge rules
  planner.py executor.py verifier.py diagnoser.py alternatives.py
  decision.py plan_reviser.py trail.py escalation.py orchestrator.py
  base.py                  shared base class (name, run(context))
  tools/                   tool registry + wrappers around existing services
  domain/                  ResumeForge-specific plan template, diagnosis rules, authority limits
  faults.py                fault-injection helper
models/agent_*.py  schemas/agent.py  api/v1/endpoints/agent.py
workers/tasks/agent_tasks.py
```

### 5.2 Components

Each component takes a typed input and returns a typed output (Pydantic models). Each class docstring states the responsibility, input, and output in two lines.

- **Planner**: from the goal (job, optional base version, target score) produces ordered steps with `depends_on` and `success_criteria`:
  `parse_jd` -> `score_candidate_versions` -> `select_base_version` -> `tailor_resume` -> `apply_suggestions` -> `verify_match` -> `track_application`.
- **Executor**: runs steps whose dependencies are satisfied, via the tool registry; records the actual outcome, not just that the call returned.
- **Verifier**: checks each step's success criteria and separates "technically completed" from "achieved its purpose" (e.g. tailoring ran but the score did not reach the target = outcome mismatch). Flags partial successes that put later steps at risk.
- **Diagnoser**: determines the root cause from structured signals. Causes: `transient_tool_error`, `low_confidence_extraction`, `weak_base_version`, `wording_gap`, `evidence_gap`, `unsupported_claim_blocked`, `target_unreachable`. Distinguishes transient (worth retrying) from structural (needs a different approach). Attaches a plain-language explanation.
- **AlternativeGenerator**: proposes at least two alternatives where possible, each with trade-offs, and keeps the still-valid parts of the plan. Alternatives: retry; switch base version; re-tailor emphasizing existing evidence; drop an unsupported claim and mark a genuine gap; deterministic JD extraction fallback; ask the user for additional evidence.
- **DecisionMaker**: chooses retry / reroute / substitute / escalate and records the rejected alternatives with reasons. Policy:

  | Cause | Normal decision |
  |---|---|
  | transient_tool_error | retry (up to the cap), then substitute or escalate |
  | low_confidence_extraction | substitute (deterministic extractor) |
  | weak_base_version | reroute (switch to the better-scoring version) |
  | wording_gap | reroute (re-tailor emphasizing existing evidence) |
  | unsupported_claim_blocked | reroute (drop the claim, mark the gap, continue) |
  | evidence_gap | escalate (awaiting human) if closing it requires evidence only the user has |
  | target_unreachable | escalate with the closest achieved score and the options |
  | attempt cap reached | forced escalation |

- **PlanReviser**: changes only the affected part of the plan. Mark replaced steps `superseded`, add new steps with `plan_revision + 1`, keep completed steps and their outputs, and re-validate dependents. Do not re-execute completed steps.
- **TrailLogger**: writes an event for every plan, step result, verification, roadblock, diagnosis, alternatives (including rejected ones), decision, plan revision, escalation, human response, and a final "lesson" event. Every event has `agent_name` (the class that produced it).
- **EscalationGuard**: enforces authority limits. The agent may **never** add unsupported claims, overwrite or activate an existing version, or set an applied/submitted status. It escalates when the target can't be reached without fabricating, when evidence only the user has is needed, or when the retry cap is hit. It packages the full trail and the remaining options for the human.
- **Orchestrator**: the only caller of the other components, through one method (e.g. `_invoke`) that calls the component, asks `TrailLogger` to record an event, and records component errors. The loop lives in one readable method (e.g. `run_goal`) with short comments marking the stages: plan, execute, verify, diagnose, alternatives, decide, revise, escalate. It enforces a per-step attempt cap (setting, default 2 reroutes, then forced escalation) and a global iteration cap, keeps the original goal as the anchor, and supports `awaiting_human` plus `resume_run(answer)`.

### 5.3 Tools (wrap existing services only)

`parse_jd`, `score_candidate_versions`, `select_base_version`, `analyze_gaps`, `tailor_resume`, `apply_suggestions` (creates a NEW version), `verify_match` (re-match the new version), `track_application` (existing valid statuses only, never applied/submitted).

`analyze_gaps` classifies each unmet requirement using existing `JobMatchItem` data as `wording_gap` (supporting evidence exists but is not surfaced) or `evidence_gap` (no supporting evidence). Derive this from existing statuses and evidence; do not invent new matching logic.

All tools return a `ToolResult`: `ok`, `data`, `error_code`, `error_message`, `transient` (bool), `meta`.

### 5.4 Fault injection

- Setting `AGENT_FAULT_INJECTION_ENABLED` (default false), in `core/config.py` and the `.env` examples.
- Fault spec: `{tool, mode: timeout | error | empty | low_confidence | unsupported_claim, affected_attempts}`. Honored only when the setting is true. Flagged `simulated` in `ToolResult.meta` and in the trail.
- `unsupported_claim`: inject a synthetic suggestion for a required JD skill with no candidate evidence **before** Truth Guard evaluation, so the real Truth Guard rejects it. Never patch or bypass Truth Guard.

### 5.5 Data model (new tables, one new Alembic revision)

- `agent_runs`: id, user_id, job_id, base_resume_version_id (nullable), target_score, status (`planning`/`running`/`awaiting_human`/`succeeded`/`escalated`/`failed`), plan (JSON), state (JSON: ids of artifacts produced so far), max_attempts_per_step, fault_injection (JSON, nullable), timestamps, finished_at.
- `agent_steps`: id, run_id, seq, key, tool, depends_on (JSON), success_criteria (JSON), status (`pending`/`running`/`succeeded`/`failed`/`skipped`/`superseded`), attempt_count, input (JSON), output (JSON), error, plan_revision, started_at, finished_at.
- `agent_events`: id, run_id, step_id (nullable), seq, event_type (`plan_created`, `step_started`, `step_result`, `verification`, `roadblock`, `diagnosis`, `alternatives`, `decision`, `plan_revised`, `escalation`, `human_response`, `lesson`, `run_completed`), agent_name, payload (JSON), summary (text), created_at.

Follow the existing model conventions (UUID PKs, timestamps, base class) discovered in Phase 0.

## 6. Scenarios (used for the demo and the tests)

- **A. Transient failure**: a tool times out once -> Diagnoser says transient -> retry -> success.
- **B. Weak base version**: the chosen version scores low and another version scores higher -> switch base -> re-tailor.
- **C. Wording gap**: evidence exists but is not surfaced -> re-tailor emphasizing it -> target reached.
- **D. Evidence gap**: required skills have no supporting evidence -> agent does not fabricate -> escalates to the user ("add evidence / accept the gap / abort") -> on `evidence_added` the user edits the profile through the existing profile APIs and the agent re-matches from the right step.
- **E. Truth Guard block**: injected unsupported claim is rejected by the real Truth Guard -> drop the claim, mark the gap, continue.
- **F. Low-confidence JD extraction**: LLM extraction fails or returns low confidence -> substitute the deterministic extractor.
- **G. Retry cap**: repeated failure on the same step -> forced escalation, not a third attempt.
- **H. Preserved progress**: after a mid-plan replan, completed steps are not executed again (count tool invocations).

## 7. API (new router under `/api/v1/agent`, same user dependency as profile/resume)

- `POST /runs` (job_id, optional base_resume_version_id, optional target_score, optional fault_injection, `async_mode` like existing endpoints)
- `GET /runs`, `GET /runs/{id}` (run plus steps), `GET /runs/{id}/events`
- `POST /runs/{id}/respond` (`evidence_added` | `accept_gap` | `abort`)
- `GET /config` (reports whether fault injection is enabled)
- Optional: `POST /runs/{id}/explain` (question about a past decision, answered from the stored trail with a deterministic fallback)
- Celery tasks `agent.run` and `agent.resume` using the same sync-to-async bridge as existing tasks; register them in `celery_app`. The agent calls services directly and must **not** enqueue other Celery tasks from inside the agent task.

## 8. Frontend (follow existing `lib/api`, `lib/hooks`, `types`, page patterns; no new dependencies)

- Types, API wrapper, React Query hooks; poll with `refetchInterval` while a run is active.
- `/agent`: list of runs plus a start form (job, optional base version, target score, and a failure-injection dropdown shown only if `GET /agent/config` says it is enabled).
- `/agent/[runId]`: goal header, status and score progress; plan panel (steps with status and attempts; superseded steps struck through); **reasoning-trail timeline** (roadblock, diagnosis, alternatives with rejected reasons, decision, plan-revision fork points, each event showing the component that produced it); **decision panel** (retry vs reroute vs escalate and why); **escalation card** with actions that call `/respond`.
- "Run Career Agent" button on the job detail page and a sidebar nav item.

## 9. Phases

**Phase 0: discovery (read-only).** Report, with exact paths, names, signatures (async/sync, params, returns), exceptions raised, and how failures surface, for: `JobDescriptionAnalyzer` / `DeterministicJDExtractor` (and its LLM fallback), `MatchingEngine` / `MatchingConfig` (score scale) / `JobMatch` / `JobMatchItem` (status values), `ResumeTailoringService` (how Truth Guard is invoked, what is persisted), `TruthGuardService` result shape, `DiffService` apply function, `ResumeService` clone/new-version, `ApplicationService` and allowed statuses, `ai/providers` and `get_llm_provider`, Celery config and the sync-to-async bridge and task result shape, ORM/Alembic conventions and the current head revision, how endpoints resolve the user, the settings pattern, test fixtures, frontend api-client/hook/type patterns, and every use of `DEFAULT_USER_ID`. Also flag any service that commits its own session or otherwise can't be called cleanly from outside an endpoint or Celery task.

**Phase 1: data model.** Models, migration, schemas, model tests. Acceptance: migration applies cleanly on top of the current head; existing tests still pass.

**Phase 2: tools and fault injection.** Registry, `ToolResult`, tool wrappers, fault injection, unit tests for each tool and fault mode. Acceptance: each tool works against the real services in tests; injected faults are flagged `simulated`.

**Phase 3: the loop.** All components plus the `Orchestrator`, `resume_run`, trail logging. Tests for scenarios A to H. Acceptance: every scenario produces the expected trail; completed steps are not re-executed; no unsupported claim is ever persisted.

**Phase 4: API and Celery.** Router, schemas, tasks, API tests including access to another user's run being rejected.

**Phase 5: frontend.** Pages and components in section 8.

**Phase 6: authority tests and evaluation.** Authority-boundary tests (no run persists an unsupported claim, activates or overwrites a version, or sets applied/submitted). Evaluation script in `scripts/`: run N seeded scenarios with fault injection through (a) a naive baseline (the existing sequential flow that restarts from scratch or stops on failure) and (b) the agent. Report completion rate, final match score, tool calls re-executed after a failure, unsupported claims persisted, and correct vs unnecessary escalations, as a markdown table.

**Phase 7: code map.** Write `docs/agent-architecture.md` from the real code: a table of every component (file, class, main methods, inputs, outputs, events written, LLM / rules / both); a sequence diagram of one run with a replan; a walkthrough from UI action to API route to Celery task to `Orchestrator.run_goal` to component calls to services to tables; a table mapping each existing service to its tool wrapper; the demo scenarios with the tests covering them; and the settings that control agent behavior. Use only real paths and names; if something isn't implemented, say so.

## 10. Risks in the base project

1. **Auth split.** Profile and resume routes resolve the token; jobs, applications, and tailoring use `DEFAULT_USER_ID`; the frontend client does not send the JWT. Everything works today because it all lands on the default user. Do not "fix" the client unless all routes are fixed together, or profile data will separate from jobs and tailoring.
2. **Nested Celery.** Do not enqueue Celery tasks from inside the agent task.
3. **Event-loop bridging.** A long loop with many DB sessions needs the same care as the existing workers.
4. **Weak local LLM.** Keep structured output constrained; rely on the deterministic fallbacks.
5. **Embedding dimension.** Code uses 768; docs say 1536 in places. Do not touch embedding tables.
6. **Version immutability.** Create new versions only.
7. **Broad exception catches** in legacy paths may hide failures from `Verifier`; check them in Phase 0.

## 11. Definition of done

- Phases 0 to 7 complete; backend tests and lint pass; the existing test suite is unchanged and passing.
- No imports from the agent package in existing modules (except registration points).
- No "PS-24" or numbered-agent naming anywhere in code, tests, or UI.
- The demo works end to end for scenarios A to G with fault injection on, and the trail UI shows which component produced each event.
