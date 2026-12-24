"""Configuration from environment variables. Secrets are never written in this repository."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

_REPOSITORY = Path(__file__).resolve().parents[3]
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
_SECRETS = ("STUDIO_DB_APP_PASSWORD", "STUDIO_DB_MIGRATION_PASSWORD", "STUDIO_VAULT_SECRET_ID")


@dataclass(frozen=True)
class EngineSettings:
    """The orchestration engine (ADR-0006). Every process with ``enabled`` is an engine node. Times in seconds."""

    enabled: bool = True
    poll_interval: float = 0.25
    batch_size: int = 20
    # How long a claimed task belongs to a node before others may take it.
    lease: int = 60
    heartbeat_interval: int = 10
    # Without a heartbeat for this long, a node's leases are released.
    node_timeout: int = 45
    # Failed advances of one execution before it needs review.
    max_attempts: int = 8
    # A schedule that fires later than this counts as missed.
    misfire_grace: int = 60


@dataclass(frozen=True)
class WorkforceSettings:
    """Workers (ADR-0007). Times in seconds."""

    # Without a heartbeat for this long, a worker counts as offline.
    offline_after: int = 45
    # How long a claimed task belongs to a worker without a heartbeat that reports it as running.
    task_lease: int = 60
    minimum_agent_version: str = "0.1.0"


@dataclass(frozen=True)
class VaultSettings:
    """HashiCorp Vault for credential values (ADR-0008). Without address and secret id, credentials
    cannot be created or used."""

    address: str = ""
    mount: str = "studio"
    role_id: str = "studio-platform"
    secret_id: str = field(default="", repr=False)
    timeout: float = 5


@dataclass(frozen=True)
class LimitSettings:
    """Requests per caller. 0 per minute: no limit, for example because a gateway in front limits them.
    ``open_executions``: per tenant, waiting ones included."""

    per_minute: int = 1200
    burst: int = 300
    open_executions: int = 10_000


@dataclass(frozen=True)
class Settings:
    db_url: str = "postgresql://localhost:5432/studio_automation"
    # The application connects as a restricted role so that row-level security applies.
    # Migrations run as the schema owner with separate credentials.
    db_app_username: str = "studio_app_user"
    db_app_password: str = ""
    # Without this password, the server does not change the schema but insists that it is current.
    db_migration_username: str = "studio"
    db_migration_password: str = ""
    db_pool_size: int = 10
    oidc_issuer: str = "http://localhost:8180/realms/studio-automation"
    # Where to ask for the issuer's keys, if that is another address than its name. Empty: the issuer.
    oidc_discovery: str = ""
    # Tokens must be issued for this API, not merely by the trusted issuer.
    oidc_audience: str = "studio-api"
    bootstrap_platform_admin_email: str = ""
    migrations_dir: Path = MIGRATIONS
    api_docs: bool = True
    engine: EngineSettings = EngineSettings()
    workforce: WorkforceSettings = WorkforceSettings()
    vault: VaultSettings = VaultSettings()
    limits: LimitSettings = LimitSettings()
    # Packages with connectors from others (ADR-0019), put there by the operator.
    extensions_dir: Path | None = None

    def __repr__(self) -> str:
        return f"Settings(db_url={self.db_url!r}, oidc_issuer={self.oidc_issuer!r}, passwords hidden)"

    @staticmethod
    def from_env(environ: Mapping[str, str] | None = None) -> "Settings":
        """Reads the environment. With STUDIO_PROFILE=local, the repository's .env supplies missing values."""
        env = dict(os.environ if environ is None else environ)
        for name in _SECRETS:  # a file, as container platforms provide secrets, keeps them out of the environment
            if file := env.get(f"{name}_FILE"):
                env[name] = Path(file).read_text(encoding="utf-8").strip()
        profile = env.get("STUDIO_PROFILE", "")
        if profile == "local":
            env = {**read_env_file(_REPOSITORY / ".env"), **env}
        default = Settings()
        return Settings(
            db_url=env.get("STUDIO_DB_URL", default.db_url).removeprefix("jdbc:"),
            db_app_username=env.get("STUDIO_DB_APP_USERNAME", default.db_app_username),
            db_app_password=env.get("STUDIO_DB_APP_PASSWORD", ""),
            db_migration_username=env.get("STUDIO_DB_MIGRATION_USERNAME", default.db_migration_username),
            db_migration_password=env.get("STUDIO_DB_MIGRATION_PASSWORD", ""),
            db_pool_size=int(env.get("STUDIO_DB_POOL_SIZE", str(default.db_pool_size))),
            oidc_issuer=env.get("STUDIO_OIDC_ISSUER_URI", default.oidc_issuer),
            oidc_discovery=env.get("STUDIO_OIDC_DISCOVERY_URI", ""),
            oidc_audience=env.get("STUDIO_OIDC_AUDIENCE", default.oidc_audience),
            bootstrap_platform_admin_email=env.get("STUDIO_BOOTSTRAP_PLATFORM_ADMIN_EMAIL", ""),
            api_docs=profile != "prod",
            engine=EngineSettings(enabled=env.get("STUDIO_ENGINE_ENABLED", "true").lower() != "false"),
            # With the local profile: the Vault container from compose.yaml.
            vault=VaultSettings(address=env.get("STUDIO_VAULT_ADDRESS",
                                                "http://127.0.0.1:8200" if profile == "local" else ""),
                                role_id=env.get("STUDIO_VAULT_ROLE_ID", default.vault.role_id),
                                secret_id=env.get("STUDIO_VAULT_SECRET_ID", "")),
            limits=LimitSettings(int(env.get("STUDIO_REQUESTS_PER_MINUTE", str(default.limits.per_minute))),
                                 int(env.get("STUDIO_REQUEST_BURST", str(default.limits.burst))),
                                 int(env.get("STUDIO_MAX_OPEN_EXECUTIONS", str(default.limits.open_executions)))),
            extensions_dir=Path(folder) if (folder := env.get("STUDIO_EXTENSIONS_DIR", "")) else None,
        )


def read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text and not text.startswith("#") and "=" in text:
            key, value = text.split("=", 1)
            values[key.strip()] = value.strip()
    return values
