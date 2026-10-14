# ResumeForge Project Context

## 1. Project Overview

ResumeForge is an AI-assisted resume engineering and job-application tracker. It is intended for job seekers who want to maintain a verified master career profile, create/version resumes, analyze job descriptions, compare candidate evidence with job requirements, generate grounded tailoring suggestions, and track applications.

Implemented functionality:

- User registration, login, JWT access tokens, onboarding state.
- Master profile CRUD for personal details, education, experience, skills, projects, and certifications.
- Deterministic profile completeness scoring.
- Resume families with immutable-ish version snapshots, branching/cloning, activation, and PDF/DOCX upload/extraction.
- Job-description CRUD, deterministic requirement extraction, optional LLM extraction, semantic/evidence-based matching, and match history.
- Resume tailoring suggestions, Truth Guard evaluation, suggestion approval/rejection, applying suggestions, and version diffs.
- Application tracking and aggregate statistics.
- Redis/Celery task infrastructure for asynchronous job analysis, matching, and tailoring.

The README claims a complete consumer journey, but the code still contains important gaps documented in section 15.

## 2. Technology Stack

- **Frontend:** Next.js 14.2, React 18, TypeScript 5, App Router, Tailwind CSS 3, Radix UI primitives, Lucide icons, Sonner notifications.
- **Frontend data/state:** TanStack React Query for server state; Zustand for sidebar/mobile UI state; React Context for authentication.
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic 2, pydantic-settings.
- **Persistence:** PostgreSQL 16 with pgvector; SQLAlchemy 2 async ORM; asyncpg; Alembic migrations.
- **Async processing/cache:** Redis 7; Celery with Redis broker/result backend.
- **Documents:** pypdf for PDF text extraction; python-docx for DOCX extraction.
- **AI abstraction:** Ollama adapter for local completion/structured extraction; OpenAI and Gemini adapters currently placeholders. Embeddings have an Ollama adapter with deterministic offline fallback.
- **Testing:** pytest, pytest-asyncio, pytest-cov, aiosqlite/httpx test support.
- **Deployment:** Docker Compose services for PostgreSQL, Redis, MailHog, FastAPI, Celery, and Next.js. Windows-native helper scripts also exist.

## 3. Complete Project Structure

Important top-level files/folders:

```text
.
├── apps/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── main.py                 FastAPI factory and module-level app
│   │   │   ├── api/v1/                 Versioned API router and endpoints
│   │   │   ├── ai/providers/            LLM interface and provider implementations
│   │   │   ├── core/                    Settings, DB, Redis, auth, logging, errors
│   │   │   ├── models/                  SQLAlchemy ORM entities
│   │   │   ├── schemas/                 Pydantic request/response models
│   │   │   ├── services/                Business logic and domain algorithms
│   │   │   └── workers/                 Celery app and background tasks
│   │   ├── alembic/                     Migration environment and revisions
│   │   ├── pyproject.toml               Backend dependencies, pytest, Ruff
│   │   ├── Dockerfile                   Backend image
│   │   └── README.md                    Backend startup instructions
│   └── frontend/
│       ├── src/app/                     Next.js routes/screens
│       │   ├── (auth)/                   Login and registration
│       │   ├── (dashboard)/              Authenticated shell and feature screens
│       │   ├── onboarding/               Onboarding wizard
│       │   ├── page.tsx                  Landing page
│       │   └── layout.tsx                Root layout/providers/metadata
│       ├── src/components/              Layout, providers, shared and UI components
│       ├── src/lib/api/                  Typed API wrappers
│       ├── src/lib/hooks/                React Query hooks
│       ├── src/lib/auth-context.tsx      Client auth/session context
│       ├── src/lib/stores/app-store.ts   Zustand UI store
│       ├── src/types/                    Frontend domain/API types
│       ├── package.json                  Frontend dependencies/scripts
│       └── Dockerfile                    Frontend image
├── packages/shared/                     Small shared-package placeholder/readme
├── tests/backend/                       Backend unit/API/integration tests
├── scripts/                             Setup, service checks, DB inspection/seeding, E2E scripts
├── docs/                                Architecture and development documentation
├── docker-compose.yml                   Main multi-service deployment
├── docker-compose.override.yml          Local Compose overrides
├── Makefile                             Common setup/run/test/migration commands
├── .env.example                         Docker-oriented environment template
└── .env.windows.example                 Windows-oriented environment template
```

Backend endpoint files:

- `app/api/v1/endpoints/auth.py`: registration, login, current user, logout, onboarding.
- `health.py`: dependency health checks.
- `profile.py`: profile and child-entity CRUD.
- `resumes.py`: resume/version lifecycle and upload.
- `jobs.py`: job CRUD, analysis, requirements, matching.
- `tailoring.py`: tailoring jobs, suggestions, applying suggestions, diffs.
- `applications.py`: application CRUD and stats.
- `tasks.py`: Celery result lookup.

Backend service files:

- `auth_service.py`: account creation/login/onboarding.
- `profile_service.py`: profile and child CRUD.
- `completeness.py`: weighted profile score.
- `resume_service.py`: resume/version lifecycle.
- `storage.py`: local filesystem storage abstraction.
- `extractor.py`: PDF/DOCX extraction.
- `jd_analyzer.py`: deterministic and optional LLM job parsing.
- `normalizer.py`: canonical skill normalization.
- `embedding.py`: embedding generation, caching, cosine similarity.
- `matching_engine.py`: evidence extraction and weighted match scoring.
- `tailoring.py`: grounded suggestions and persistence.
- `truth_guard.py`: claim/metric/skill grounding checks.
- `diff_service.py`: text/snapshot diffs and applying accepted suggestions.
- `job_service.py`, `application_service.py`: domain orchestration.

## 4. Architecture

```text
Browser
  -> Next.js frontend (:3000)
  -> REST calls to FastAPI (:8000/api/v1)
  -> SQLAlchemy async -> PostgreSQL/pgvector (:5432)
  -> Redis (:6379) -> Celery worker
                           -> PostgreSQL
                           -> configured AI/embedding service
  -> MailHog SMTP in development (configuration exists; usage is limited)
```

`app.main:create_app()` configures CORS, exception handlers, docs (debug only), lifespan logging, and includes `api_v1_router`. The router mounts all feature routers below `/api/v1`.

Long-running analysis/matching/tailoring can be dispatched with `async_mode=true` where supported. Celery tasks create a new async DB session and call the same services used by synchronous routes.

## 5. Data Flow

### Registration/login

1. Frontend calls `/api/v1/auth/register` or `/login`.
2. `AuthService` normalizes email, hashes passwords with PBKDF2-HMAC-SHA256, creates `User` and `Profile`, and returns an HMAC-SHA256 JWT.
3. `AuthProvider` stores token/user in browser `localStorage` and routes to onboarding/dashboard.

### Profile

Profile screens call typed API wrappers through React Query hooks. `ProfileService` scopes child records through the authenticated/default user’s profile, commits changes, and returns ORM objects validated by Pydantic response schemas.

### Resume upload

1. Browser sends multipart PDF/DOCX to `/resumes/{resume_id}/versions/upload`.
2. Endpoint validates extension, non-empty content, and 10 MB maximum.
3. `ResumeService` stores the file through `LocalStorageProvider`, extracts text through `PdfExtractor`/`DocxExtractor`, creates a new `ResumeVersion`, and persists extracted content.
4. Versions can be cloned, activated, compared, and used as matching/tailoring targets.

### Job analysis and matching

1. Browser creates a `JobDescription`.
2. `/jobs/{id}/analyze` runs `JobDescriptionAnalyzer` synchronously or dispatches `job.analyze`.
3. Text is normalized and classified into requirements, skills, experience, education, certifications, responsibilities, and importance levels. Optional LLM extraction is provider-dependent.
4. `/jobs/{id}/match` calls `MatchingEngine` or dispatches `job.match`.
5. Candidate evidence is collected from profile entities and optionally resume text. Scores combine required skills, preferred skills, experience, project relevance, and semantic alignment using default weights `0.35/0.15/0.20/0.15/0.15`.
6. `JobMatch` and `JobMatchItem` records preserve overall score, component scores, statuses, and evidence.

### Tailoring

1. `/resumes/{version_id}/tailor` creates or dispatches a tailoring job for a resume version and job.
2. `ResumeTailoringService` builds a candidate knowledge base, generates overlap-based grounded suggestions, validates each with `TruthGuardService`, and persists suggestions/evidence.
3. Client can update suggestion status, apply accepted suggestions into a new version, and request a diff.

### Application tracking

The applications screen creates/updates/deletes `Application` records linked optionally to a job, resume, and resume version. Stats aggregate statuses for the pipeline.

## 6. Database

Schema is managed by Alembic revisions `001` through `005`:

- `users`: UUID, email, full name, role, nullable hashed password, onboarding flag, active flag, timestamps.
- `profiles`: one-to-one with user; contact/headline/summary/links/preferences/years of experience/status.
- `educations`: profile FK; institution, degree, field, dates, GPA/percentage, description.
- `experiences`: profile FK; company/title, employment/location/dates, current flag, description/achievements/source/confidence.
- `skills`: profile FK; name/category/proficiency/source/confidence.
- `projects`: profile FK; name/description/technologies/role/dates/URLs/achievements/metrics.
- `certifications`: profile FK; name, issuer, dates, credential ID/URL.
- `resumes`: user FK; title/description/target role/company, active version pointer, status, timestamps.
- `resume_versions`: resume FK and optional self-parent FK; version number, target job ID, file path, extracted text, JSON snapshot, change summary/status/error/creator.
- `job_descriptions`: user FK; title/employment/raw and normalized text/status.
- `job_analyses`: one analysis per job; status, summary, counts, raw analysis JSON, timestamps.
- `job_requirements`: job FK; text/category/importance/experience years/extracted skill/confidence.
- `job_skill_requirements`: job FK; normalized skill/importance/confidence and optional requirement FK.
- `job_matches`: job/profile/resume target, overall score, JSON breakdown/weights, status/error, timestamps.
- `job_match_items`: match FK and optional requirement FK; status, matched entity/evidence, similarity, score, summary.
- `embedding_records`: source type/id, chunk text/hash, vector, model name/dimension, metadata JSON, timestamp.
- `resume_tailoring_jobs`: user/resume-version/job links, status, prompt/model metadata, error/timestamps.
- `resume_suggestions`: tailoring-job/resume links, section/type, original/proposed content, reason, confidence, status, Truth Guard status/reason, claim breakdown JSON.
- `suggestion_evidence`: suggestion link, evidence type/id/source/supporting text/confidence.
- `applications`: user link, optional job/resume/version links, company/position/status/location/salary/job URL/applied date/timestamps.

Relationships generally use cascading deletes from user/profile/resume/job to child rows. Important query patterns use SQLAlchemy `select`, ownership predicates (`user_id`, profile IDs), and `selectinload` to avoid async lazy-loading problems.

The embedding model constant is 768 in code, despite documentation referring to 1536 in places; verify the active migration/model before changing vector dimensions.

## 7. API

All paths below are prefixed with `/api/v1`. Request and response shapes are defined in `apps/backend/app/schemas/*.py`; responses are generally ORM-to-Pydantic models. Authentication means `Authorization: Bearer <JWT>` where the endpoint actually resolves it.

| Method | Path | Request | Response | Auth/location |
|---|---|---|---|---|
| GET | `/health` | none | service statuses for DB/Redis | Public; `endpoints/health.py` |
| POST | `/auth/register` | email, full_name, password | access token + user | Public; `auth.py` |
| POST | `/auth/login` | email, password | access token + user | Public; `auth.py` |
| GET | `/auth/me` | none | current user | `get_current_user`; `auth.py` |
| POST | `/auth/logout` | none | message | No server-side revocation; `auth.py` |
| POST | `/auth/onboarding/complete` | onboarding flag | user | `get_current_user`; `auth.py` |
| GET/PUT | `/profile` | profile update on PUT | profile with child collections | token/default fallback; `profile.py` |
| GET | `/profile/completeness` | none | overall + section percentages | token/default fallback |
| GET/POST/PUT/DELETE | `/profile/education` and `/{id}` | education payload | education/204 | token/default fallback |
| GET/POST/PUT/DELETE | `/profile/experience` and `/{id}` | experience payload | experience/204 | token/default fallback |
| GET/POST/PUT/DELETE | `/profile/skills` and `/{id}` | skill payload | skill/204 | token/default fallback |
| GET/POST/PUT/DELETE | `/profile/projects` and `/{id}` | project payload | project/204 | token/default fallback |
| GET/POST/PUT/DELETE | `/profile/certifications` and `/{id}` | certification payload | certification/204 | token/default fallback |
| GET/POST | `/resumes` | resume metadata on POST | resume family with versions | token/default fallback; `resumes.py` |
| GET/PUT/DELETE | `/resumes/{id}` | metadata update on PUT | resume/204 | token/default fallback |
| GET/POST | `/resumes/{id}/versions` | version metadata/snapshot | version | token/default fallback |
| GET | `/resumes/{id}/versions/{version_id}` | none | version | token/default fallback |
| POST | `/resumes/{id}/versions/{version_id}/clone` | new version number | cloned version | token/default fallback |
| POST | `/resumes/{id}/versions/{version_id}/activate` | none | resume | token/default fallback |
| POST | `/resumes/{id}/versions/upload` | multipart PDF/DOCX + optional version fields | extracted version | token/default fallback |
| POST | `/resumes/{version_id}/tailor` | job ID/options per `TailoringRequest` | tailoring job | implementation currently uses legacy default scoping; `tailoring.py` |
| GET | `/resumes/tailoring-jobs/{job_id}` or `/resumes/{version_id}/tailoring-jobs/{job_id}` | none | tailoring job | legacy/default scoping |
| GET | `/resumes/{version_id}/tailoring-jobs` | none | tailoring jobs | legacy/default scoping |
| PATCH | `/resumes/suggestions/{suggestion_id}` | suggestion status/update | suggestion | legacy/default scoping |
| POST | `/resumes/{version_id}/apply-suggestions` | accepted suggestion IDs/options | new applied version/result | legacy/default scoping |
| GET | `/resumes/{version_id}/diff/{compare_version_id}` | none | diff | legacy/default scoping |
| GET/POST/PUT/DELETE | `/jobs` and `/jobs/{id}` | job metadata/raw text | job | Current routes pass `DEFAULT_USER_ID`; `jobs.py` |
| POST | `/jobs/{id}/analyze` | `async_mode` query flag | analysis or queued result | Current routes use default user |
| GET | `/jobs/{id}/analysis` | none | job analysis | Current routes use default user |
| GET | `/jobs/{id}/requirements` | optional category/importance | requirements | Current routes use default user |
| POST | `/jobs/{id}/match` | target type/resume version/weights per schema; `async_mode` | match or queued result | Current routes use default user |
| GET | `/jobs/{id}/matches` and `/matches/{match_id}` | none | match history/detail | Current routes use default user |
| GET | `/tasks/{task_id}` | none | Celery result/status | `tasks.py`; inspect implementation for exact result shape |
| GET | `/applications` | optional status query | applications | Current routes use `DEFAULT_USER_ID`; `applications.py` |
| GET | `/applications/stats` | none | status counts | Current routes use default user |
| POST | `/applications` | company/position/status and optional links | application | Current routes use default user |
| GET/PUT/PATCH/DELETE | `/applications/{id}` | update/delete payload | application/204 | Current routes use default user |

## 8. Frontend

Important screens:

- `/`: public landing/value proposition; redirects authenticated users.
- `/login`, `/register`: auth forms.
- `/onboarding`: multi-step profile/resume setup wizard.
- `/dashboard`: readiness, resume/job/application overview.
- `/profile`: master profile editing.
- `/resumes`, `/resumes/upload`, `/resumes/[id]`, `/resumes/[id]/tailor`: resume/version/upload/tailoring UI.
- `/jobs`, `/jobs/new`, `/jobs/[id]`, `/jobs/[id]/matches/[matchId]`: job intake, analysis, matching, evidence.
- `/applications`: pipeline tracker.
- `/settings`: account/settings UI.

`components/providers.tsx` creates the React Query client and wraps the app with `AuthProvider` and Sonner. `components/layout/*` provides the authenticated shell/sidebar/topbar. `components/ui/*` contains reusable Radix/Tailwind-style primitives.

`lib/api/*` contains typed wrappers. `lib/hooks/*` uses React Query queries/mutations and invalidation/refetch. `lib/auth-context.tsx` stores `resumeforge_token` and `resumeforge_user` in `localStorage`, loads `/auth/me`, and handles login/register/logout/onboarding routing. `lib/stores/app-store.ts` only manages sidebar collapse and mobile-menu state.

Important implementation detail: `lib/api/client.ts` sets JSON headers and parses errors, but the shown shared client does not attach the stored JWT to requests. Upload uses a separate raw `fetch`. This must be resolved before relying on browser-authenticated calls.

## 9. Backend

`app/api/v1/router.py` is the single registration point. Endpoints are thin controllers; services own DB access and domain logic; SQLAlchemy models own persistence shape; Pydantic schemas define API contracts.

`core/config.py` loads cached settings from environment/`.env`. `core/database.py` creates the async SQLAlchemy engine/session. `core/redis.py` checks Redis. `core/dependencies.py` resolves user identity. `core/security.py` implements password hashing and JWT signing/verification. `core/exceptions.py` registers API error handling and `core/logging.py` configures structlog.

Celery imports `foundation`, `job_tasks`, and `tailoring_tasks`. `job.analyze`, `job.match`, and `resume.tailor` bridge synchronous Celery execution to async services using an event loop and `AsyncSessionLocal`.

## 10. Important Functions/Classes

- `create_app()` (`app/main.py`): constructs FastAPI, middleware, handlers, router, lifespan.
- `Settings`/`get_settings()`: validated cached runtime configuration.
- `hash_password`, `verify_password`, `create_access_token`, `decode_access_token`: auth primitives.
- `get_current_user_id`, `get_current_user`: token/default-user resolution and active-user lookup.
- `AuthService`: register/login/user lookup/onboarding.
- `ProfileService`: profile and child CRUD.
- `calculate_profile_completeness`: fixed 100-point profile score.
- `ResumeService`: resume families, version lineage, upload/extraction, activation.
- `LocalStorageProvider`: safe local file persistence; 10 MB limit.
- `PdfExtractor`, `DocxExtractor`: document-to-text conversion.
- `DeterministicJDExtractor`/`JobDescriptionAnalyzer`: requirement extraction and persistence.
- `SkillNormalizer`: aliases/canonical skill names.
- `EmbeddingService`/`OllamaEmbeddingProvider`/`FallbackEmbeddingProvider`: cached vectors and offline deterministic vectors.
- `MatchingEngine`/`CandidateEvidenceExtractor`: evidence collection and weighted match records.
- `TruthGuardService`: knowledge-base construction and claim validation.
- `ResumeTailoringService`: grounded suggestion generation, Truth Guard persistence, evidence links.
- `DiffService`: text/snapshot comparison and accepted-suggestion application.
- `ApplicationService`: pipeline CRUD and stats.
- `useAuth`, React Query hooks, and `useAppStore`: frontend auth/server/UI state boundaries.

## 11. Authentication and Authorization

Passwords are stored as `salt$PBKDF2-derived-key` using 100,000 SHA-256 iterations. Access tokens are hand-built HS256 JWTs containing `sub`, `iat`, and `exp`, signed with `SECRET_KEY`. Refresh-token creation exists but there is no refresh endpoint or server-side token store/revocation.

`get_current_user_id` accepts `Bearer` tokens. If the header is absent, it returns the hard-coded `DEFAULT_USER_ID` for backward compatibility/tests; invalid supplied headers return 401. `get_current_user` loads the user and checks `is_active`.

Profile and resume routes use this dependency. Job, application, and much of tailoring code currently passes the legacy default ID directly, so claimed multi-tenant isolation is not consistently wired. Authorization is ownership-by-query rather than a separate policy/role framework; `role` is stored but not used for access control.

## 12. External Services

- PostgreSQL/pgvector: primary database and vector storage.
- Redis: health checks, Celery broker/result backend, intended cache/pub/sub.
- Ollama: local LLM and embeddings at `OLLAMA_BASE_URL`.
- OpenAI/Gemini: configuration and placeholder provider classes only; their generative/embedding methods raise `NotImplementedError`.
- MailHog: local SMTP target in Compose; production documentation mentions external SMTP providers, but email workflows are not fully implemented in the inspected code.
- Local filesystem: default resume storage; no S3/GCS implementation is present.

## 13. Configuration

Backend settings are in `app/core/config.py` and loaded from environment or `.env`. Important variables:

- `DATABASE_URL`, `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`
- `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`
- `LLM_PROVIDER`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`
- `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_EMBED_MODEL`
- `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBED_MODEL`
- `SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`
- `APP_NAME`, `APP_VERSION`, `DEBUG`, `ENVIRONMENT`, `ALLOWED_ORIGINS`, `API_V1_PREFIX`

Frontend uses `NEXT_PUBLIC_API_URL` at build/runtime in the browser. Compose service names are used inside Docker; `localhost` is required for host-browser access.

## 14. Important Implementation Details

- Do not treat README claims as authoritative when they differ from code.
- Preserve async SQLAlchemy patterns and eager-load relationships with `selectinload` before accessing collections.
- Preserve ownership predicates when adding queries; do not copy the legacy `DEFAULT_USER_ID` pattern into new authenticated code.
- Resume versions are intended as snapshots. New versions should reference a parent and avoid mutating historical content.
- PDF/DOCX upload is extension-based plus size-checked; text extraction is synchronous inside the API request.
- Matching is explainable and evidence-oriented, not a pure database vector search. Default scoring weights and thresholds live in `MatchingConfig`.
- Truth Guard uses regexes, normalized skill overlap, candidate corpus text, and evidence; it is deterministic/rule-based even though tailoring is described as AI-driven.
- LLM provider selection is abstracted through `get_llm_provider`, but only Ollama has a real implementation in the inspected code.
- API errors use FastAPI exceptions and the frontend `ApiClientError`; avoid silent success fallbacks when extending behavior.
- Alembic is the source of deployed schema. Update migration files when changing ORM schema.
- The default local storage path is hard-coded as `d:/ResumeForge/storage/resumes` unless a provider base directory is injected; this is Windows-specific and may not match the current checkout.

## 15. Known Limitations / Incomplete Features

- Frontend auth token is persisted but the shared API client does not visibly add `Authorization`; authenticated browser requests may therefore fall back to the default user or fail depending on route.
- Job and application endpoints explicitly use `DEFAULT_USER_ID`, unlike profile/resume endpoints. Multi-tenant isolation is incomplete.
- Tailoring endpoints also contain legacy default-user scoping in the inspected implementation.
- Missing auth header intentionally falls back to a synthetic user, which is unsuitable for production security.
- Logout only tells the client to clear storage; JWTs remain valid until expiry.
- Refresh-token generation exists without a refresh flow.
- OpenAI and Gemini providers are placeholders and always fail for completion/structured extraction/embeddings.
- Documentation names Gemini/Ollama model choices that do not always match `.env.example` or code defaults.
- The deterministic embedding fallback is pseudo-semantic and should not be treated as production-quality semantic retrieval.
- LLM extraction is optional; deterministic JD parsing is the reliable baseline.
- Local filesystem storage is not production object storage; no S3/GCS adapter was found.
- `scripts/seed_db.py` is explicitly a Phase 0 stub.
- Email/MailHog infrastructure is configured, but a complete transactional-email implementation was not found.
- Some architecture documentation describes parsing/analysis task modules that are not present; actual Celery modules are `foundation.py`, `job_tasks.py`, and `tailoring_tasks.py`.
- Documentation claims 1536-dimensional vectors while code uses an `EMBEDDING_DIM` of 768; verify migrations/database before changing dimensions.
- There are broad exception catches in some legacy cleanup/fallback paths; preserve explicit error behavior when modifying them.

## 16. Modification Guide

| Feature/change | Normally modify |
|---|---|
| Auth, password, JWT, onboarding | `app/core/security.py`, `core/dependencies.py`, `services/auth_service.py`, `api/v1/endpoints/auth.py`, `schemas/auth.py`, frontend `auth-context.tsx` and `lib/api/auth.ts` |
| Profile fields/child entities | `models/profile.py` or child model, `schemas/profile.py`, `services/profile_service.py`, `api/v1/endpoints/profile.py`, matching/Truth Guard evidence code, Alembic migration, frontend profile types/API/hooks/page |
| Resume metadata/versioning | `models/resume*.py`, `schemas/resume.py`, `services/resume_service.py`, `api/v1/endpoints/resumes.py`, migration, frontend resume API/hooks/pages |
| File upload/storage/extraction | `services/storage.py`, `services/extractor.py`, resume service/endpoint, upload frontend API/page; add a migration only if persisted fields change |
| Job parsing/requirements | `models/job_*.py`, `schemas/job.py`, `services/jd_analyzer.py`, `job_service.py`, `api/v1/endpoints/jobs.py`, worker `job_tasks.py`, frontend jobs API/hooks/pages |
| Matching/scoring/evidence | `matching_engine.py`, `embedding.py`, job-match models/schemas/service, tests, optionally worker/frontend match screens |
| Tailoring/Truth Guard | `services/tailoring.py`, `truth_guard.py`, `diff_service.py`, tailoring models/schemas/endpoint, worker `tailoring_tasks.py`, frontend tailoring API/hooks/pages |
| Applications pipeline | `models/application.py`, `schemas/application.py`, `services/application_service.py`, `api/v1/endpoints/applications.py`, migration, frontend application API/hooks/page |
| Background task | `workers/celery_app.py`, appropriate `workers/tasks/*.py`, task API/status handling, tests, Compose worker command if imports change |
| New runtime setting | `core/config.py`, `.env.example`, Windows/Docker examples, Compose/docs, and the relevant consuming service |
| Database schema | ORM model plus ordered Alembic revision; update schemas/services/tests and avoid relying on `Base.metadata.create_all` in deployed environments |
| Frontend server-state behavior | `lib/api/*.ts`, `lib/hooks/*.ts`, feature page/components, `types/*.ts`; invalidate related React Query keys after mutations |
| Frontend layout/UI state | `components/layout/*`, `components/shared/*`, `components/ui/*`, `lib/stores/app-store.ts`, relevant route layout/page |

