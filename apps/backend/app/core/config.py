"""Application configuration via pydantic-settings.

All runtime configuration is sourced exclusively from environment variables
(or a .env file in the backend root). No secrets are hard-coded here.
"""

from __future__ import annotations

import functools

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central settings object for the ResumeForge backend.

    Values are loaded in priority order:
      1. Real environment variables
      2. Variables declared in a .env file (if present)
      3. Field defaults defined below

    Required fields (no default) will raise a ``ValidationError`` at startup
    if they are not provided, which is intentional — fail-fast is safer than
    running with missing configuration.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #
    APP_NAME: str = "ResumeForge"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"  # development | staging | production
    AGENT_FAULT_INJECTION_ENABLED: bool = False
    AGENT_MAX_ITERATIONS: int = 30
    AGENT_MAX_ATTEMPTS_PER_STEP: int = 3
    AGENT_MAX_REROUTES_PER_STEP: int = 2
    AGENT_BASE_VERSION_SCORE_THRESHOLD: int = 20  # absolute floor: below this the resume is no basis to build on
    # ---- MCP (Model Context Protocol) -------------------------------------
    # "mcp": the agent's Executor calls its tools through the ResumeForge MCP server.
    # "direct": plain Python calls (used by unit tests).
    AGENT_TOOL_TRANSPORT: str = "mcp"
    # Where the Executor finds the MCP tool server. The backend serves it at /mcp/;
    # each worker runs its own copy on port 8765 so the work stays on the worker.
    AGENT_MCP_URL: str = "http://127.0.0.1:8000/mcp/"
    # Shared secret that only the agent knows: the internal pipeline tools refuse callers without it.
    MCP_INTERNAL_TOKEN: str = "resumeforge-internal-dev-token"
    MCP_WRITE_LIMIT_PER_MINUTE: int = 20

    # ---- Guardrails ---------------------------------------------------------
    AGENT_TOOL_TIMEOUT_SECONDS: int = 180     # one tool call may not run longer than this
    AGENT_MAX_ACTIVE_RUNS_PER_USER: int = 3   # runs running at the same time for one person
    AGENT_MAX_HUMAN_ROUNDS: int = 3           # "I added evidence" answers allowed per run
    JD_MAX_CHARS: int = 30000                 # longest job description accepted
    LLM_MAX_REQUIREMENTS: int = 60            # cap on requirements taken from the language model

    # ------------------------------------------------------------------ #
    # API
    # ------------------------------------------------------------------ #
    API_V1_PREFIX: str = "/api/v1"
    ALLOWED_ORIGINS: list[str] = ["http://localhost:3000"]
    # Optional pattern for extra allowed origins, e.g. the Render frontend:
    # https://resumeforge-web[a-z0-9-]*\.onrender\.com
    ALLOWED_ORIGIN_REGEX: str = ""

    # Run the batch-scoring workers inside this server instead of separate containers
    # (for hosts like Render's free plan). 0 = off; use worker containers via CLUSTER_WORKERS.
    EMBEDDED_WORKERS: int = 0
    EMBEDDED_WORKER_CAPACITY: int = 1
    EMBEDDED_WORKER_RESTART_SECONDS: int = 30

    # ------------------------------------------------------------------ #
    # Database  (required — no default)
    # ------------------------------------------------------------------ #
    DATABASE_URL: str
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # ------------------------------------------------------------------ #
    # Redis  (required — no default)
    # ------------------------------------------------------------------ #
    REDIS_URL: str

    # ------------------------------------------------------------------ #
    # Celery  (required — no default)
    # ------------------------------------------------------------------ #
    CELERY_BROKER_URL: str
    CELERY_RESULT_BACKEND: str

    # ------------------------------------------------------------------ #
    # AI / LLM providers
    # ------------------------------------------------------------------ #
    LLM_PROVIDER: str = "ollama"  # ollama | openai | gemini

    OLLAMA_BASE_URL: str = "http://ollama:11434"
    OLLAMA_MODEL: str = "llama3.1:8b"
    OLLAMA_EMBED_MODEL: str = "nomic-embed-text"

    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o"
    OPENAI_EMBED_MODEL: str = "text-embedding-3-small"

    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = ""  # empty: pick a current Flash model automatically
    GEMINI_EMBED_MODEL: str = ""  # empty: pick a current Gemini embedding model automatically

    # ------------------------------------------------------------------ #
    # Security (stubs — Phase 1)
    # ------------------------------------------------------------------ #
    SECRET_KEY: str = "CHANGE_ME_IN_PRODUCTION"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #
    @field_validator("DATABASE_URL")
    @classmethod
    def use_async_postgres_driver(cls, v: str) -> str:
        """Hosting platforms (e.g. Render) give "postgres://" or "postgresql://" URLs; the app needs asyncpg."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix):]
        return v

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, v: str) -> str:
        """Ensure ENVIRONMENT is one of the recognised deployment tiers."""
        allowed = {"development", "staging", "production"}
        if v not in allowed:
            raise ValueError(f"ENVIRONMENT must be one of {allowed}, got {v!r}")
        return v

    @field_validator("LLM_PROVIDER")
    @classmethod
    def validate_llm_provider(cls, v: str) -> str:
        """Ensure LLM_PROVIDER names a supported provider."""
        allowed = {"ollama", "openai", "gemini"}
        if v not in allowed:
            raise ValueError(f"LLM_PROVIDER must be one of {allowed}, got {v!r}")
        return v


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings singleton.

    Uses ``lru_cache`` so the .env file is read only once per process
    lifetime.  During tests, call ``get_settings.cache_clear()`` before
    overriding environment variables.
    """
    return Settings()
