# Career Agent — Phase 0 Discovery Report

> **Read-only inspection.** No files have been edited. This report documents every service, convention, and risk area the spec (§9, Phase 0) asks for, with exact paths, signatures, and line numbers.

---

## 1. JD Analyzer & Deterministic Extractor

**File:** [jd_analyzer.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/jd_analyzer.py)

### Classes

| Class | Lines | Role |
|---|---|---|
| `DeterministicJDExtractor` | 43–168 | Rule-based requirement extraction (regex, section parsing) |
| `JobDescriptionAnalyzer` | 170–346 | Orchestrates deterministic + optional LLM extraction, persists `JobAnalysis` & `JobRequirement` |
| `LLMRequirementItem` (Pydantic) | 28–35 | Structured schema for LLM output |
| `LLMJDParsingResult` (Pydantic) | 37–40 | Wrapper with `summary` + `requirements: List[LLMRequirementItem]` |

### Key signatures

```python
# DeterministicJDExtractor (sync)
def normalize_text(self, text: str) -> str
def parse_sections_and_items(self, text: str) -> List[Dict[str, Any]]
def _classify_line(self, line: str) -> Tuple[str, Optional[str], Optional[float]]

# JobDescriptionAnalyzer
def __init__(self, session: AsyncSession, llm_provider: Optional[LLMProvider] = None)
async def analyze_job(self, job: JobDescription) -> JobAnalysis
```

### LLM fallback cascade

1. Deterministic extraction runs **unconditionally** first (L203).
2. If no `llm_provider` was injected, tries `get_llm_provider(settings)` at runtime (L210–216); failure is caught by broad `except Exception` and silently sets `self.llm = None`.
3. If LLM is available, calls `self.llm.extract_structured(prompt, LLMJDParsingResult, system_prompt)` (L217–240); failure caught by broad `except Exception`, falls back to deterministic results.
4. If both produce zero items, up to 10 raw-text lines are used as fallback requirements.

### How failures surface

- LLM failures are **completely masked** from callers. They surface only as metadata: `raw_analysis_json["source"] = "DETERMINISTIC"` instead of `"LLM"`.
- Extraction status: `"COMPLETED"` if any items found, `"AI_PROCESSING_UNAVAILABLE"` if zero items from all sources.
- DB commit (`L344`) is unguarded — SQLAlchemy errors will bubble up.

> [!WARNING]
> **Broad exception catches at L214 and L237** will hide LLM errors from the agent's `Verifier`. The agent tool wrapper should check `raw_analysis_json["source"]` to detect silent LLM fallback.

---

## 2. Matching Engine

**File:** [matching_engine.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/matching_engine.py)

### Classes

| Class | Lines | Role |
|---|---|---|
| `MatchingWeights` (dataclass) | 30–41 | Default weights: `required=0.35, preferred=0.15, experience=0.20, project=0.15, semantic=0.15` |
| `MatchingConfig` (dataclass) | 44–49 | `match_threshold=0.78`, `partial_threshold=0.58`, `weights` |
| `EvidenceItem` (dataclass) | 52–60 | Structured evidence extracted from profile/resume |
| `CandidateEvidenceExtractor` | 62–168 | Extracts evidence from `Profile` + optional `ResumeVersion` |
| `MatchingEngine` | 170–479 | Full match computation, persistence, scoring |

### Key signatures

```python
def __init__(self, session: AsyncSession, config: Optional[MatchingConfig] = None)

async def compute_match(
    self, job: JobDescription, profile: Profile,
    resume_version: Optional[ResumeVersion] = None,
    custom_weights: Optional[MatchingWeights] = None,
) -> JobMatch
```

### Score scales

| What | Scale | Location |
|---|---|---|
| `JobMatch.overall_score` | **0–100** (clamped, 1 decimal) | L452–460 |
| `JobMatch.breakdown_scores` (each component) | **0–100** | L413–450 |
| `JobMatchItem.score` | **0.0–1.0** (2 decimals) | L402 |

### Status values on `JobMatchItem`

`"MATCHED"` / `"PARTIAL"` / `"MISSING"` / `"UNKNOWN"` — determined by thresholds in `MatchingConfig`.

### Exception handling

**None.** Zero `try/except` blocks. Any embedding, DB, or arithmetic failure propagates unhandled — good for agent `Verifier` visibility.

### Auto-analysis trigger

[`JobService.match_job`](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/job_service.py#L181-L184): if no requirements exist yet, calls `analyze_job(job)` on the fly before matching.

---

## 3. JobMatch & JobMatchItem Models

**File:** [job_match.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/models/job_match.py)

### `JobMatch` (table: `job_matches`, L22–110)

| Column | Type | Notes |
|---|---|---|
| `id` | `Uuid` PK | `default=uuid.uuid4` |
| `job_id` | FK `job_descriptions.id` | CASCADE |
| `user_id` | FK `users.id` | CASCADE |
| `profile_id` | FK `profiles.id` | CASCADE |
| `resume_version_id` | FK `resume_versions.id` | nullable, SET NULL |
| `target_type` | `String(50)` | `"PROFILE"` or `"RESUME_VERSION"` |
| `overall_score` | `Float` | 0–100 |
| `breakdown_scores` | `JSON` | dict |
| `score_weights` | `JSON` | dict |
| `status` | `String(50)` | `"PENDING"` / `"PROCESSING"` / `"COMPLETED"` / `"FAILED"` / (Celery: `"QUEUED"`) |
| `error_detail` | `Text` | nullable |

Relationships: `job`, `profile`, `resume_version`, `items` (cascade `all, delete-orphan`).

### `JobMatchItem` (table: `job_match_items`, L112–186)

| Column | Type | Notes |
|---|---|---|
| `status` | `String(50)` | `"MATCHED"` / `"PARTIAL"` / `"MISSING"` / `"UNKNOWN"` |
| `score` | `Float` | 0.0–1.0 |
| `matched_entity_type` | `String(50)` | `SKILL`/`EXPERIENCE`/`PROJECT`/etc. or `"NONE"` |
| `evidence_summary` | `Text` | up to 300 chars |
| `evidence_source` | `String(50)` | `USER_PROVIDED`/`RESUME_PARSED`/`AI_INFERRED`/`IMPORTED`/`NONE` |

Composite index: `ix_job_match_items_match_status` on `(job_match_id, status)`.

---

## 4. Tailoring Service

**File:** [tailoring.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/tailoring.py) (341 lines)

### Key signature

```python
async def create_tailoring_job(
    self, db: AsyncSession, user_id: uuid.UUID,
    resume_version: ResumeVersion, job_description: JobDescription,
    profile: Profile, existing_job_match: Optional[Any] = None,
) -> ResumeTailoringJob
```

### How Truth Guard is invoked

1. **Build knowledge base** (L81–84): `self.truth_guard.build_candidate_knowledge_base(profile, resume_version)`
2. **Generate rule-based suggestions** (L86): `self._generate_grounded_suggestions(...)` — sync, pure logic, no DB.
3. **Validate each suggestion** (L96–103):
   ```python
   evaluation = self.truth_guard.validate_suggestion(
       section, suggestion_type, original_content,
       proposed_content, knowledge_base, supporting_evidence
   )
   ```
4. **Persist**: `ResumeSuggestion` with `truth_guard_status=evaluation.status`, `confidence=evaluation.overall_confidence`, `claim_breakdown_json`; plus `SuggestionEvidence` records.

### Session commits

- `db.flush()` after creating `ResumeTailoringJob` (L77) and each `ResumeSuggestion` (L132).
- `db.commit()` on success (L154) and on failure (L170, then re-raises).

> [!IMPORTANT]
> The service **commits its own session**. The agent must pass the same `AsyncSession` and expect the tailoring service to commit. This is the pattern across all existing services.

---

## 5. Truth Guard Service

**File:** [truth_guard.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/truth_guard.py) (416 lines)

### Result dataclasses

```python
@dataclass
class ClaimCheckResult:
    claim_text: str
    status: str  # "VERIFIED" | "PARTIALLY_SUPPORTED" | "UNSUPPORTED" | "REQUIRES_REVIEW"
    detected_metrics: List[str]
    unsupported_metrics: List[str]
    detected_skills: List[str]
    unsupported_skills: List[str]
    reasons: List[str]
    evidence_ids: List[str]

@dataclass
class TruthGuardEvaluation:
    status: str  # "VERIFIED" | "PARTIALLY_SUPPORTED" | "UNSUPPORTED" | "REQUIRES_REVIEW"
    reason: str
    claims: List[ClaimCheckResult]
    supported_evidence: List[Dict[str, Any]]
    overall_confidence: float  # 0.0–1.0
```

### Key signatures

```python
def build_candidate_knowledge_base(self, profile, resume_version=None) -> Dict[str, Any]
def extract_claims(self, text: str) -> List[str]
def extract_metrics(self, text: str) -> List[str]
def extract_candidate_skills_in_text(self, text: str) -> List[str]

def validate_suggestion(
    self, section: str, suggestion_type: str,
    original_content: Optional[str], proposed_content: str,
    knowledge_base: Dict[str, Any],
    supporting_evidence: Optional[List[Dict[str, Any]]] = None,
) -> TruthGuardEvaluation
```

- All methods are **sync** and **pure** (no DB, no session, no exceptions caught).
- `REMOVE` and `REORDER` auto-pass as `VERIFIED`.
- Unsupported metric → `UNSUPPORTED` (confidence 0.2).

---

## 6. Diff Service & apply_accepted_suggestions

**File:** [diff_service.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/diff_service.py) (291 lines)

### Key signatures

```python
def compute_text_diff(self, original_text: str, updated_text: str) -> Dict[str, Any]
def compute_snapshot_diff(self, original_snapshot, updated_snapshot) -> Dict[str, Any]

def apply_accepted_suggestions(
    self, base_snapshot: Optional[Dict[str, Any]],
    accepted_suggestions: List[Any],
) -> Dict[str, Any]  # returns a NEW snapshot dict

def render_snapshot_to_text(self, snapshot: Dict[str, Any]) -> str
```

### How new versions are created from applied suggestions

`apply_accepted_suggestions` is a **pure dict transformation** (no DB). The actual `ResumeVersion` creation happens in the **endpoint** [`tailoring.py:apply_suggestions`](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/api/v1/endpoints/tailoring.py#L261-L290):

1. Calls `diff_service.apply_accepted_suggestions(base_snapshot, suggestions)` → `updated_snapshot`.
2. Calls `diff_service.render_snapshot_to_text(updated_snapshot)` → `updated_text`.
3. Computes next version number (e.g. `v1.0` → `v1.1`).
4. Instantiates `ResumeVersion(resume_id=..., version_number=..., parent_version_id=parent_rv.id, extracted_text=updated_text, structured_snapshot=updated_snapshot, status="READY", ...)`.
5. `db.add(new_version)` + `await db.commit()`.

> [!IMPORTANT]
> The agent's `apply_suggestions` tool must replicate this same endpoint logic (or call the endpoint). It cannot call `DiffService` alone — the DB version creation is in the endpoint, not the service.

---

## 7. Resume Service (clone / new-version)

**File:** [resume_service.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/resume_service.py) (305 lines)

### Key signatures

```python
async def create_version(
    self, resume_id: uuid.UUID, data: ResumeVersionCreate,
    user_id: uuid.UUID = DEFAULT_USER_ID,
) -> Optional[ResumeVersion]

async def clone_version(
    self, resume_id: uuid.UUID, source_version_id: uuid.UUID,
    clone_data: ResumeVersionClone, user_id: uuid.UUID = DEFAULT_USER_ID,
) -> Optional[ResumeVersion]

async def activate_version(
    self, resume_id: uuid.UUID, version_id: uuid.UUID,
    user_id: uuid.UUID = DEFAULT_USER_ID,
) -> Optional[Resume]
```

- `create_version`: creates a new `ResumeVersion` with `parent_version_id = data.parent_version_id or resume.active_version_id`, commits.
- `clone_version`: copies `extracted_text`, `structured_snapshot`, `file_path`, `target_job_id` from source, sets new `version_number` and `parent_version_id = source_version.id`, commits.
- All methods commit their own session.

### Broad exception catch

`delete_resume` has `except Exception: pass` on file cleanup (L128–129) — cosmetic, won't affect agent.

---

## 8. Application Service & Statuses

**File:** [application_service.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/application_service.py) (150 lines)

### Allowed statuses

No Python `Enum`; stored as `String(50)`, uppercased at runtime. The six recognized statuses (from `get_stats` at L133–148):

| Status | Notes |
|---|---|
| `APPLIED` | default |
| `SCREENING` | |
| `INTERVIEWING` | |
| `OFFERED` | |
| `REJECTED` | |
| `WITHDRAWN` | |

### Key signatures

```python
async def list_applications(self, user_id=DEFAULT_USER_ID, status=None) -> List[Application]
async def get_application(self, application_id, user_id=DEFAULT_USER_ID) -> Optional[Application]
async def create_application(self, data: ApplicationCreate, user_id=DEFAULT_USER_ID) -> Application
async def update_application(self, application_id, data: ApplicationUpdate, user_id=DEFAULT_USER_ID) -> Optional[Application]
async def delete_application(self, application_id, user_id=DEFAULT_USER_ID) -> bool
async def get_stats(self, user_id=DEFAULT_USER_ID) -> ApplicationStatsResponse
```

All methods commit their own session. Zero `try/except` blocks.

> [!NOTE]
> Per the spec (§5.2, EscalationGuard), the agent must **never** set status to `APPLIED` or `SUBMITTED` (spec mentions these as authority limits). The service has no validation blocking this — the agent's `EscalationGuard` must enforce it. There is no `SUBMITTED` status in the existing code — only the six above.

---

## 9. AI Providers & `get_llm_provider`

**File:** [ai/providers/base.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/ai/providers/base.py)

### `LLMProvider` abstract methods (all async)

```python
async def complete(self, prompt: str, system_prompt: str = "") -> str
async def extract_structured(self, prompt: str, schema: type[T], system_prompt: str = "") -> T
async def embed(self, text: str) -> list[float]
async def embed_batch(self, texts: list[str]) -> list[list[float]]
async def health_check(self) -> dict[str, Any]
```

### Factory

```python
def get_llm_provider(settings: Settings) -> LLMProvider  # L116–154
```

Routes by `settings.LLM_PROVIDER.lower()`: `"ollama"` → `OllamaProvider`, `"openai"` → `OpenAIProvider`, `"gemini"` → `GeminiProvider`.

### Implementation status

| Provider | File | Status |
|---|---|---|
| `OllamaProvider` | [ollama.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/ai/providers/ollama.py) | **Real** — uses `httpx.AsyncClient`, supports `extract_structured` with Pydantic validation |
| `OpenAIProvider` | [openai.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/ai/providers/openai.py) | **Placeholder** — all methods raise `NotImplementedError` |
| `GeminiProvider` | [gemini.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/ai/providers/gemini.py) | **Placeholder** — all methods raise `NotImplementedError` |

---

## 10. Celery Configuration & Sync-to-Async Bridge

**File:** [celery_app.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/workers/celery_app.py)

### Task modules registered (L34–38)

- `app.workers.tasks.foundation`
- `app.workers.tasks.job_tasks`
- `app.workers.tasks.tailoring_tasks`

### Existing tasks

| Task name | File | Signature |
|---|---|---|
| `foundation.health_check` | `foundation.py` | `def health_check(self: Task) -> dict` |
| `job.analyze` | `job_tasks.py` | `def analyze_job_task(self, job_id: str, user_id: str) -> Dict` |
| `job.match` | `job_tasks.py` | `def match_job_task(self, job_id: str, payload_dict: Dict, user_id: str) -> Dict` |
| `resume.tailor` | `tailoring_tasks.py` | `def tailor_resume_task(self, resume_version_id: str, job_description_id: str, user_id: str) -> Dict` |

### Sync-to-async bridge pattern

Both `job_tasks.py` (L20–27) and `tailoring_tasks.py` (L24–31) define:

```python
def _run_async(coro):
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)
```

Each task defines an internal `async def _do_work()` coroutine, creates `async with AsyncSessionLocal() as session:`, and returns `_run_async(_do_work())`.

### Task result shapes

- **Success:** `{"status": "COMPLETED", "job_id": ..., ...}` (plus domain-specific fields)
- **Failure:** `{"status": "FAILED", "error": "..."}` or `{"status": "FAILED", "job_id": ..., "error": "..."}`

---

## 11. ORM & Alembic Conventions

### Base class

[`database.py` L25–31](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/core/database.py#L25-L31): `class Base(DeclarativeBase): pass`

### UUID pattern

```python
id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
```

### Timestamp pattern

```python
created_at: Mapped[datetime] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
)
updated_at: Mapped[datetime] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
    onupdate=lambda: datetime.now(timezone.utc), nullable=False
)
```

### FK pattern

```python
mapped_column(Uuid(as_uuid=True), ForeignKey("table.id", ondelete="CASCADE"), nullable=False, index=True)
```

### Current Alembic head

**Revision:** `005_user_auth_schema` (down: `004_applications_schema`)
File: [005_user_auth_schema.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/alembic/versions/005_user_auth_schema.py)

The new agent migration must be `006_*` with `down_revision = "005_user_auth_schema"`.

---

## 12. User Resolution & `DEFAULT_USER_ID`

### `DEFAULT_USER_ID`

**Value:** `uuid.UUID("00000000-0000-0000-0000-000000000001")`

Defined identically in **three** files:
- [profile_service.py L34](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/profile_service.py#L34)
- [resume_service.py L25](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/resume_service.py#L25)
- [application_service.py L15](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/services/application_service.py#L15)

### `get_current_user_id` ([dependencies.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/core/dependencies.py))

```python
async def get_current_user_id(
    authorization: Optional[str] = Header(None),
) -> uuid.UUID:
```

- No header → returns `DEFAULT_USER_ID`.
- Invalid/expired token → HTTP 401.

### `get_current_user`

```python
async def get_current_user(
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> User:
```

- Looks up user by ID; auto-creates for default ID if missing.
- Checks `is_active` (403 if not).

### Endpoints using `Depends(get_current_user_id)` (token-aware)

- `auth.py`: `/me`, `/onboarding/complete` (`get_current_user`)
- `profile.py`: all 18 endpoints
- `resumes.py`: all 11 endpoints

### Endpoints hardcoding `DEFAULT_USER_ID` (ignoring auth header)

- **`jobs.py`**: all endpoints — `DEFAULT_USER_ID` passed directly to `JobService`
- **`tailoring.py`**: all endpoints — `DEFAULT_USER_ID` for profile queries, `create_tailoring_job`, and `created_by` on new versions
- **`applications.py`**: all endpoints — `DEFAULT_USER_ID` passed directly to `ApplicationService`

> [!IMPORTANT]
> Per spec §4.4 and §10 risk 1: the agent must follow the **profile/resume convention** (`Depends(get_current_user_id)`), not the hardcoded `DEFAULT_USER_ID` pattern. This is consistent with the existing auth split.

---

## 13. Settings Pattern

**File:** [config.py](file:///c:/Users/Admin/Documents/resumeforge/apps/backend/app/core/config.py)

```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8",
        case_sensitive=False, extra="ignore",
    )
    # App
    APP_NAME, APP_VERSION, DEBUG, ENVIRONMENT
    # API
    API_V1_PREFIX, ALLOWED_ORIGINS
    # Database
    DATABASE_URL, DATABASE_POOL_SIZE, DATABASE_MAX_OVERFLOW
    # Redis/Celery
    REDIS_URL, CELERY_BROKER_URL, CELERY_RESULT_BACKEND
    # AI
    LLM_PROVIDER (default "ollama"), OLLAMA_*, OPENAI_*, GEMINI_*
    # Security
    SECRET_KEY, ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_DAYS

@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
```

The agent needs to add `AGENT_FAULT_INJECTION_ENABLED: bool = False` here (Phase 2).

---

## 14. Test Fixtures

**File:** [conftest.py](file:///c:/Users/Admin/Documents/resumeforge/tests/backend/conftest.py)

- **DB:** In-memory SQLite with `aiosqlite` (`sqlite+aiosqlite:///:memory:`), `Base.metadata.create_all`, yields `AsyncSession`, drops all tables on teardown.
- **Client fixtures:** `async_client` (mocked DB+Redis health), `async_client_no_mocks`, `client_with_db` (dependency-overridden real DB session).
- **Test pattern:** `pytest-asyncio`, `httpx.AsyncClient` + `ASGITransport(app=fastapi_app)`, `dependency_overrides[get_db]`.
- **Model import:** `import app.models` at L24 to register all ORM metadata before `create_all`.

The agent tests should use the same `db_session` and `client_with_db` fixtures. New agent models must be imported in `app/models/__init__.py` to be picked up by `Base.metadata.create_all`.

---

## 15. Frontend Patterns

### API client ([client.ts](file:///c:/Users/Admin/Documents/resumeforge/apps/frontend/src/lib/api/client.ts))

- Custom `ApiClient` class wrapping `fetch`.
- **Does NOT attach JWT.** Only sets `Content-Type: application/json`.
- Errors throw `ApiClientError` with `status`, `error`, `message`.

### Auth context ([auth-context.tsx](file:///c:/Users/Admin/Documents/resumeforge/apps/frontend/src/lib/auth-context.tsx))

- Stores `resumeforge_token` and `resumeforge_user` in `localStorage`.
- Provides `login`, `register`, `logout`, `completeOnboarding`, `refreshUser`.
- Validates token on mount via `authApi.getMe()`.

### Hooks pattern

TanStack React Query v5. Standard pattern:
- `useQuery` for reads, `useMutation` for writes.
- Cache invalidation via `queryClient.invalidateQueries({ queryKey: [...] })`.
- Files: `use-profile.ts`, `use-resumes.ts`, `use-jobs.ts`, `use-applications.ts`, `use-tailoring.ts`, `use-system-health.ts`.

### Types

Separate files per domain in `src/types/`: `api.ts`, `auth.ts`, `profile.ts`, `resume.ts`, `job.ts`, `application.ts`, `tailoring.ts`. Barrel export from `index.ts`.

### Navigation

[sidebar.tsx](file:///c:/Users/Admin/Documents/resumeforge/apps/frontend/src/components/layout/sidebar.tsx): `primaryNav` array with items `{name, href, icon}`. Add "Career Agent" → `/agent` here (Phase 5).

### Route structure

Dashboard routes inside `(dashboard)/layout.tsx` which wraps with `Shell` (sidebar + topbar). New agent routes go under `app/(dashboard)/agent/`.

---

## 16. Services That Commit Their Own Session

> [!IMPORTANT]
> Every existing service commits its own session. This is the established pattern.

| Service | Commits at |
|---|---|
| `ResumeTailoringService.create_tailoring_job` | L77 (flush), L132 (flush), L154 (commit), L170 (commit on error) |
| `ResumeService.create_version` | flush + commit |
| `ResumeService.clone_version` | flush + commit |
| `ResumeService.activate_version` | commit |
| `MatchingEngine.compute_match` | L477 commit |
| `JobDescriptionAnalyzer.analyze_job` | L344 commit |
| `ApplicationService.create_application` | commit |
| `ApplicationService.update_application` | commit |

The agent's Orchestrator must **share the same session** with tool calls and expect services to commit. Do not wrap service calls in an outer transaction — the services commit internally.

---

## 17. Broad Exception Catches (Spec §10.7)

| File | Line | Catch | Risk for Agent |
|---|---|---|---|
| `jd_analyzer.py` | L214 | `except Exception` on `get_llm_provider` | Masks provider config errors; agent sees deterministic fallback silently |
| `jd_analyzer.py` | L237 | `except Exception` on `extract_structured` | Masks LLM call failures; agent sees deterministic fallback silently |
| `tailoring.py` | L139–142 | `except Exception` on UUID parse | Cosmetic; sets `ev_id = None` |
| `tailoring.py` | L166–172 | `except Exception` on overall job | Sets `FAILED` in DB, then **re-raises** — agent will see it |
| `resume_service.py` | L128–129 | `except Exception: pass` on file cleanup | Cosmetic; won't affect agent |
| `resume_service.py` | L276–278 | `except Exception` on text extraction | Sets `status = "FAILED"`, `error_detail`; propagates to caller |

**Mitigation for agent**: The `parse_jd` tool wrapper should check `raw_analysis_json["source"]` to detect masked LLM fallback and report it as `low_confidence_extraction` if the source is `"DETERMINISTIC"` when an LLM was expected.

---

## 18. Spec Conflicts & Open Questions

### 18.1 No conflict found with code

The spec is consistent with the code for all service signatures, model shapes, and patterns.

### 18.2 Clarifications needed

| # | Question | Spec reference |
|---|---|---|
| 1 | The spec says the agent must never set `applied/submitted` status. The existing statuses are `APPLIED`, `SCREENING`, `INTERVIEWING`, `OFFERED`, `REJECTED`, `WITHDRAWN`. There is no `SUBMITTED`. Should the agent be allowed to set `APPLIED`, or is it restricted to a different initial status like `SCREENING`? | §5.2 EscalationGuard |
| 2 | The spec (§5.3) says `track_application` should use "existing valid statuses only, never applied/submitted." Should the agent set `SCREENING` as the initial status when tracking? | §5.3 |
| 3 | The tailoring endpoint's `apply_suggestions` creates the new `ResumeVersion` inline (not via `ResumeService`). The agent's `apply_suggestions` tool should replicate this logic directly. Confirm this is acceptable vs. refactoring into a service method. | §5.3 |
| 4 | `DiffService.apply_accepted_suggestions` returns a new snapshot dict but does not create a DB version. The version creation code lives in the endpoint. Should the agent tool call the endpoint via HTTP, or replicate the DB logic directly (which is not in a service)? | Phase 2 |

---

## 19. Proposed Package Layout (ready for Phase 1)

Following spec §5.1, adapted to match repo conventions:

```
apps/backend/app/
├── services/agent/           # generic engine + ResumeForge rules
│   ├── __init__.py
│   ├── base.py               # AgentComponent base class
│   ├── planner.py            # Planner
│   ├── executor.py           # Executor
│   ├── verifier.py           # Verifier
│   ├── diagnoser.py          # Diagnoser
│   ├── alternatives.py       # AlternativeGenerator
│   ├── decision.py           # DecisionMaker
│   ├── plan_reviser.py       # PlanReviser
│   ├── trail.py              # TrailLogger
│   ├── escalation.py         # EscalationGuard
│   ├── orchestrator.py       # Orchestrator
│   ├── tools/                # tool registry + wrappers
│   │   ├── __init__.py
│   │   ├── registry.py
│   │   ├── parse_jd.py
│   │   ├── score_versions.py
│   │   ├── select_base.py
│   │   ├── analyze_gaps.py
│   │   ├── tailor_resume.py
│   │   ├── apply_suggestions.py
│   │   ├── verify_match.py
│   │   └── track_application.py
│   ├── domain/               # ResumeForge-specific rules
│   │   ├── __init__.py
│   │   ├── plan_template.py
│   │   ├── diagnosis_rules.py
│   │   └── authority_limits.py
│   └── faults.py             # fault injection
├── models/
│   └── agent.py              # AgentRun, AgentStep, AgentEvent
├── schemas/
│   └── agent.py              # Pydantic schemas
├── api/v1/endpoints/
│   └── agent.py              # API router
└── workers/tasks/
    └── agent_tasks.py        # Celery tasks
```

New Alembic migration: `006_agent_tables.py` (down: `005_user_auth_schema`).

---

> **Phase 0 complete.** No files were edited. Awaiting your confirmation to proceed with Phase 1 (data model).
