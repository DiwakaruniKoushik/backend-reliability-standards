# app/config.py
import os
from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings

# Absolute path to the repo-root .env, computed from THIS file's location
# (app/config.py -> repo root is one level up from app/). This makes .env
# loading independent of the current working directory, which is the usual
# reason "the .env isn't loaded": pydantic's default env_file=".env" is
# resolved against CWD, so running uvicorn from a different directory misses
# it. Pinning an absolute path fixes that.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_ENV_FILE = _REPO_ROOT / ".env"


class Settings(BaseSettings):
    """
    Failure-Rate Engine Backend Configuration.

    Matches the SLIKWORKS house pattern: secrets/URLs from env, localhost
    fallbacks for local dev. CORS origins are built by the `allowed_origins`
    @property and assigned to ALLOWED_ORIGINS in __init__ -- this is the
    pattern that avoids the pydantic-settings v2 comma-separated-env boot
    crash (never type a List field directly off a comma-separated env var).

    Phase 1 note: this service is STATELESS. MongoDB / Supabase settings are
    present for parity and for when the taxonomy moves to Mongo, but nothing
    reads them yet.
    """

    # ==========================================================================
    # ENVIRONMENT DETECTION
    # ==========================================================================
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "local")

    #: Send campaigns to a paired machine even when this server could run them
    #: itself.
    #:
    #: By default local LTspice wins, because on a developer's box a round trip
    #: to a runner is slower and buys nothing. The consequence is that a dev box
    #: can NEVER exercise the path production actually takes -- the runner sits
    #: connected and idle while the server quietly runs everything in-process,
    #: which looks identical in the UI and is not. Set this to test that path,
    #: or on a host that has LTspice but should still dispatch.
    PREFER_RUNNER: bool = os.getenv("PREFER_RUNNER", "").strip().lower() in (
        "1", "true", "yes", "on")
    RAILWAY_ENVIRONMENT: str = os.getenv("RAILWAY_ENVIRONMENT", "")

    # ==========================================================================
    # MONGODB CONFIGURATION (dormant in Phase 1 -- stateless calc)
    # ==========================================================================
    MONGODB_URL: str = os.getenv(
        "MONGODB_URL",
        os.getenv("MONGOURL", "mongodb://localhost:27017"),
    )
    DATABASE_NAME: str = os.getenv("DATABASE_NAME", "slikworks_reliability")
    MONGODB_DATABASE: str = os.getenv("MONGODB_DATABASE", "slikworks_reliability")

    # ==========================================================================
    # SUPABASE CONFIGURATION (from env; unused in Phase 1)
    # ==========================================================================
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_ANON_KEY: str = os.getenv("SUPABASE_ANON_KEY", "")
    SUPABASE_JWT_SECRET: str = os.getenv("SUPABASE_JWT_SECRET", "")

    # ==========================================================================
    # AI / LLM CONFIGURATION (Anthropic only)
    # ==========================================================================
    # ANTHROPIC_API_KEY: consumed by the netlist parser's subcircuit->family
    # classifier -- the ONLY LLM touch-point in this backend.
    # LLM_MODEL: env-selectable so the model can be swapped without a code change.
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "claude-sonnet-4-6")    
    
    # ==========================================================================
    # API CONFIGURATION
    # ==========================================================================
    API_V1_PREFIX: str = "/api/v1"
    SERVICE_PORT: int = int(os.getenv("PORT", "5004"))

    # ==========================================================================
    # CORS ORIGINS
    # Set CORS_ORIGINS env var as a comma-separated list of extra origins.
    # Localhost origins are always included.
    #
    # IMPORTANT: the env var is CORS_ORIGINS, and ALLOWED_ORIGINS is NOT a
    # settings field -- it is a plain attribute assigned in __init__. Declaring
    # a List[str] field whose name matches an env var makes pydantic-settings
    # v2 try to json.loads() that env var, which crashes on a comma-separated
    # (non-JSON) value ("error parsing value for field ..."). Reading the raw
    # var manually under a DIFFERENT name and splitting it ourselves avoids the
    # trap entirely. This is the SLIKWORKS house pattern.
    # ==========================================================================
    @property
    def allowed_origins(self) -> List[str]:
        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT

        origins = [
            "http://localhost:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
        ]

        if env == "production":
            origins.extend([
                "https://slikworks.app",
                "https://www.slikworks.app",
            ])
        elif env == "preview":
            origins.extend([
                "https://slikworks-frontend.vercel.app",
            ])

        custom_origins = os.getenv("CORS_ORIGINS", "")
        if custom_origins:
            origins.extend([o.strip() for o in custom_origins.split(",") if o.strip()])

        return origins

    class Config:
        env_file = str(_ENV_FILE)
        case_sensitive = True
        extra = "allow"
        env_ignore_empty = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # ALLOWED_ORIGINS is a derived, non-field attribute. object.__setattr__
        # sets it without pydantic treating it as a model field.
        object.__setattr__(self, "ALLOWED_ORIGINS", self.allowed_origins)

        env = self.RAILWAY_ENVIRONMENT or self.ENVIRONMENT
        print("🔧 Failure-Rate Engine Backend Configuration:")
        print(f"   Environment: {env}")
        print(f"   .env file: {_ENV_FILE} (exists: {_ENV_FILE.exists()})")
        print(f"   MongoDB URI: {self._mask_uri(self.MONGODB_URL)} (dormant in Phase 1)")
        print(f"   Database: {self.DATABASE_NAME}")
        print(f"   Service Port: {self.SERVICE_PORT}")
        print(f"   CORS Origins: {len(self.ALLOWED_ORIGINS)} configured")

    @staticmethod
    def _mask_uri(uri: str) -> str:
        if "mongodb://" not in uri and "mongodb+srv://" not in uri:
            return uri
        parts = uri.split("@")
        if len(parts) > 1:
            scheme = uri.split("://")[0]
            return f"{scheme}://***@{parts[1]}"
        return "mongodb://localhost:27017"


settings = Settings()