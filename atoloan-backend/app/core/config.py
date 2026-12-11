"""
Centralised application settings.

Secret loading priority (highest → lowest):
  1. Environment variables  — set by Vault Agent sidecar in Kubernetes
                              (sources /vault/secrets/*.env before uvicorn starts)
  2. .env file              — used for local development only; silently ignored
                              when absent (e.g. inside a container)

Non-secret config (PGHOST, PGPORT, PGDATABASE, CORS_ORIGINS)
is supplied via the Kubernetes ConfigMap (atoloan-infra/k8s) for
deployed environments and via the .env file locally.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Database
    database_url: str = ""
    pghost: str = "localhost"
    pgport: int = 5432
    pguser: str = ""
    pgpassword: str = ""
    pgdatabase: str = "atoloan"

    # atoloans-rate-sheets: rate sheet parsing + ingestion, behind /ratesheetuploader
    # and /update. Called with this service's own token from Hydra (audience
    # atoloans-rate-sheets). Parsing a long rate sheet with Claude can take a few
    # minutes, hence the generous timeout.
    rate_sheet_service_url: str = "http://localhost:8002"
    rate_sheet_service_timeout: float = 300.0

    # AWS / S3 (user-uploaded documents)
    aws_region: str = "us-east-2"
    s3_bucket_name: str = ""

    # CORS allowed origins (comma-separated)
    # Set via CORS_ORIGINS env var (ConfigMap) or .env for local dev
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    # Customers sign in at auth.<domain> (atoloans-auth + Hydra); the gateway
    # (oauth2-proxy) passes their access token as X-Auth-Request-Access-Token, or a
    # client sends Authorization: Bearer. Checked by atoloans-auth-client: issued by
    # AUTH_ISSUER (https://auth.atoloans.com), audience including AUTH_AUDIENCE.
    # Without AUTH_ISSUER every customer route answers 503.
    auth_issuer: str = ""
    auth_audience: str = "atoloans-api"
    # Service tokens (auth plan step 4, app/core/security.py). Other services call
    # here with Hydra's tokens for audience atoloans-api; this service calls
    # atoloans-rate-sheets as the Hydra client AUTH_CLIENT_ID with AUTH_CLIENT_SECRET
    # (client credentials). Unset secret = rate sheet calls fail (502).
    auth_client_id: str = "atoloan-api"
    auth_client_secret: str = ""
    # Only where the issuer URL isn't reachable from here (local docker setups)
    auth_token_url: str = ""
    auth_jwks_url: str = ""

    # Swagger UI / OpenAPI schema — on for local dev only
    enable_docs: bool = False

    model_config = SettingsConfigDict(
        # env_file is silently ignored when the file does not exist,
        # so this is safe inside containers where there is no .env file.
        env_file=str(_ENV_FILE) if _ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
