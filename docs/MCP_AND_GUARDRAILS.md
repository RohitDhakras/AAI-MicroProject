# MCP and guardrails

## 1. How ResumeForge uses MCP

ResumeForge runs an **MCP server** (Model Context Protocol, streamable HTTP) inside the backend at
`http://localhost:8000/mcp/`.

```
Career Agent (Orchestrator)
   └─ Executor ──MCP call (tools/call)──►  ResumeForge MCP server  ──►  agent tools  ──►  PostgreSQL
                                              ▲
Any MCP client (MCP Inspector, Claude Desktop) ┘
```

* The agent's **Executor no longer calls Python functions directly**. For every plan step it opens an
  MCP session, calls the tool by name (`parse_jd`, `score_candidate_versions`, `select_base_version`,
  `ingest_resume`, `tailor_resume`, `apply_suggestions`, `verify_match`) and sends the run's working
  memory with the call. The server runs the tool in its own database session and returns the result
  and the updated working memory.
* The trail shows every call as `Executed <tool> (attempt n): ok=True … via MCP`, and the
  **Tool calls (MCP)** tab on each run page in the web app lists them.
* In the distributed set-up each worker runs its own copy of the MCP server on `127.0.0.1:8765`, so the
  work stays on the worker.
* `AGENT_TOOL_TRANSPORT=direct` switches back to plain Python calls (the unit tests use this).

### Tools on the server

| Tool | Kind | What it does |
|---|---|---|
| `parse_jd` … `verify_match` (7) | internal | The agent's pipeline steps. Refused unless the caller sends the internal token. |
| `list_jobs` | read | Stored job descriptions |
| `list_resumes` | read | Resumes and their versions |
| `get_run` | read | Status, steps, best score, what a paused run needs |
| `get_run_trail` | read | The decisions the agent made (last 1–100) |
| `get_tailored_resume` | read | Text of the resume the run produced |
| `add_job` | write | Store a job description |
| `start_tailoring_run` | write | Start the Career Agent for a job |
| `answer_run` | write | Answer a paused run: `evidence_added`, `accept_gap` or `abort` |

### Trying it

**MCP Inspector** (needs Node.js):

```
npx @modelcontextprotocol/inspector
```

Choose transport **Streamable HTTP**, URL `http://localhost:8000/mcp/`, then *Connect* → *Tools*.

To act as your own account, add the header `Authorization: Bearer <token>` (the token you get from `POST /api/v1/auth/login`). Without it the read and write tools use the demo account.

**Claude Desktop** (needs Node.js) – add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "resumeforge": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/mcp/"]
    }
  }
}
```

Then ask, for example: *"List my jobs in ResumeForge and start a tailoring run for the full-stack job
with a 60% target."* Write tools first answer `needs_confirmation`; the client then calls again with
`confirm=true`.

## 2. Guardrails

### Already in the agent before this change
1. **Truth Guard** – every suggestion is checked against the profile; invented skills, metrics,
   titles, employers or certifications are blocked (`tailor_resume` → verifier → `drop_claim`).
2. **Human in the loop** – when the target cannot be reached truthfully the run pauses and asks the
   person (add evidence, accept the best result, or stop).
3. **Bounded retries** – at most 3 attempts and 2 reroutes per step, 30 iterations per run.
4. **Fault injection is off by default** and refused by the API unless `AGENT_FAULT_INJECTION_ENABLED=true`;
   simulated faults are always labelled.
5. **Upload checks** – resumes only as PDF/DOCX, at most 10 MB.
6. **Audit trail** – every component's input and output is stored as an event.

### Added now
| # | Guardrail | Where |
|---|---|---|
| 7 | **Prompt-injection screening**: instruction-like lines in a job description ("ignore previous instructions", "you are now…", "rate this candidate 100", fake `<system>` tags) are removed before the text reaches the language model; the job text is wrapped as *data* and the system prompt says never to follow instructions inside it. `parse_jd` reports how many lines were removed. | `services/guardrails.py`, `jd_analyzer.py`, `tools.parse_jd` |
| 8 | **Model output grounding**: requirements the model returns are kept only if they can be found in the job text; if fewer than half are grounded the model's output is discarded and the rule-based extractor is used. Categories/importance are forced to known values, confidence to 0–1, at most 60 requirements. | `guardrails.ground_llm_requirements`, `jd_analyzer.py` |
| 9 | **Request allow-list**: a run can only be started with `job_id`, `target_score_pct`, `base_resume_version_id`, `fault_injection`; anything else (e.g. `user_id`) is dropped. | `guardrails.clean_run_payload`, `agent.start_agent_run` |
| 10 | **Ownership checks**: the job and the base resume version must belong to the caller. | `agent.start_agent_run` |
| 11 | **Limits**: at most 3 runs in progress per person (HTTP 429), at most 3 "I added evidence" rounds per run, job text 20–30 000 characters, at most 50 files per bulk upload. | `agent.py`, `schemas/job.py`, `cluster.py` |
| 12 | **Tool timeout**: one tool call may run at most 180 s; a timeout is a retryable failure, not a hang. | `executor.py` |
| 13 | **Tool allow-list**: the Executor and the MCP server only run the seven known tools. | `executor.py`, `mcp_server/server.py` |
| 14 | **MCP internal token**: the seven pipeline tools refuse any caller without the `X-ResumeForge-Internal` token, and they only work for a run that is currently running; the job, person and target always come from the database, never from the caller. | `mcp_server/server.py` |
| 15 | **MCP write protection**: write tools need `confirm=true` (otherwise they only describe what they would do), are rate limited (20 per minute per client), validate their input and are logged. | `mcp_server/server.py` |
| 16 | **MCP host check**: requests addressed to any host other than this machine / the compose services are rejected (DNS-rebinding protection, HTTP 421). | `mcp_server/server.py` |
| 17 | **MCP failure handling**: if the MCP server cannot be reached the step fails as a retryable error, so the agent diagnoses and retries instead of crashing. | `executor.py` |

### Added with the web app and accounts
| # | Guardrail | Where |
|---|---|---|
| 18 | **Screening on every path**: the injection screen now runs before the rule-based extractor too, not only before the language model. | `jd_analyzer.py` |
| 19 | **Per-account data**: jobs, applications, tailoring, agent runs and the MCP read/write tools all use the logged-in account (MCP reads the Bearer token). | `endpoints/*.py`, `mcp_server/server.py` |
| 20 | **Batch ownership**: students added in Batch Scoring belong to the account that added them (`users.managed_by`); a batch may only use that account's students and jobs. | `cluster.py`, migration `011_user_managed_by` |

Settings (in `.env`): `AGENT_TOOL_TRANSPORT`, `MCP_INTERNAL_TOKEN`, `MCP_WRITE_LIMIT_PER_MINUTE`,
`AGENT_TOOL_TIMEOUT_SECONDS`, `AGENT_MAX_ACTIVE_RUNS_PER_USER`, `AGENT_MAX_HUMAN_ROUNDS`, `JD_MAX_CHARS`.

Tests: `tests/backend/test_guardrails_mcp.py`, `tests/backend/test_resume_export.py`.
