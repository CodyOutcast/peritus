from functools import lru_cache
from pathlib import Path
import os
import json
import tempfile
import tomllib

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)
    database_dsn: str = "dbname=peritus host=/var/run/postgresql user=peritus_lab"
    data_dir: Path = Path("/var/lib/peritus")
    config_file: Path = Path(__file__).resolve().parents[2] / "config/application.toml"
    dashboard_hostname: str = "localhost"
    execution_dashboard_enabled: bool = False
    dashboard_username: str = "owner"
    dashboard_password_hash: SecretStr = SecretStr("")
    dashboard_session_secret: SecretStr = SecretStr("")
    helius_api_key: SecretStr = SecretStr("")
    deepinfra_api_key: SecretStr = SecretStr("")
    deepseek_api_key: SecretStr = SecretStr("")
    unifuncs_api_key: SecretStr = SecretStr("")
    jupiter_api_key: SecretStr = SecretStr("")
    trading_wallet_address: str = ""
    signer_keypair_file: Path | None = None
    cos_endpoint: SecretStr = SecretStr("")
    cos_bucket: str = ""
    cos_region: str = ""
    cos_secret_id: SecretStr = SecretStr("")
    cos_secret_key: SecretStr = SecretStr("")
    cos_security_token: SecretStr = SecretStr("")
    monitor_alert_url: SecretStr = SecretStr("")
    monitor_heartbeat_url: SecretStr = SecretStr("")
    secure_cookies: bool = True
    policy: dict = Field(default_factory=dict)

    @property
    def login_ready(self) -> bool:
        return (
            self.dashboard_password_hash.get_secret_value().startswith("$argon2id$")
            and len(self.dashboard_session_secret.get_secret_value()) >= 32
        )

    @property
    def missing_cos(self) -> list[str]:
        names = {
            "COS_BUCKET": self.cos_bucket,
            "COS_REGION": self.cos_region,
            "COS_SECRET_ID": self.cos_secret_id.get_secret_value(),
            "COS_SECRET_KEY": self.cos_secret_key.get_secret_value(),
        }
        return [name for name, value in names.items() if not value]


ENV_FIELDS = {
    "PERITUS_DATABASE_DSN": "database_dsn",
    "PERITUS_DATA_DIR": "data_dir",
    "PERITUS_CONFIG_FILE": "config_file",
    "PERITUS_DASHBOARD_HOSTNAME": "dashboard_hostname",
    "PERITUS_EXECUTION_DASHBOARD_ENABLED": "execution_dashboard_enabled",
    "PERITUS_DASHBOARD_USERNAME": "dashboard_username",
    "PERITUS_DASHBOARD_PASSWORD_HASH": "dashboard_password_hash",
    "PERITUS_DASHBOARD_SESSION_SECRET": "dashboard_session_secret",
    "HELIUS_API_KEY": "helius_api_key",
    "DEEPINFRA_API_KEY": "deepinfra_api_key",
    "DEEPSEEK_API_KEY": "deepseek_api_key",
    "UNIFUNCS_API_KEY": "unifuncs_api_key",
    "JUPITER_API_KEY": "jupiter_api_key",
    "PERITUS_TRADING_WALLET_ADDRESS": "trading_wallet_address",
    "PERITUS_SIGNER_KEYPAIR_FILE": "signer_keypair_file",
    "TencentCloud_COS_endpoint": "cos_endpoint",
    "COS_BUCKET": "cos_bucket",
    "COS_REGION": "cos_region",
    "COS_SECRET_ID": "cos_secret_id",
    "COS_SECRET_KEY": "cos_secret_key",
    "COS_SECURITY_TOKEN": "cos_security_token",
    "PERITUS_ALERT_WEBHOOK_URL": "monitor_alert_url",
    "PERITUS_HEARTBEAT_URL": "monitor_heartbeat_url",
}

ALIASES = {
    "COS_BUCKET": ("TencentCloud_COS_BUCKET",),
    "COS_REGION": ("TencentCloud_COS_REGION",),
    "COS_SECRET_ID": ("TencentCloud_SECRET_ID", "TencentCloud_COS_SECRET_ID"),
    "COS_SECRET_KEY": ("TencentCloud_SECRET_KEY", "TencentCloud_COS_SECRET_KEY"),
    "COS_SECURITY_TOKEN": ("TencentCloud_SECURITY_TOKEN", "TencentCloud_COS_SECURITY_TOKEN"),
}


def normalize_values(values: dict) -> dict:
    values = dict(values)
    for canonical, aliases in ALIASES.items():
        supplied = {values[name] for name in (canonical, *aliases) if values.get(name)}
        if len(supplied) > 1:
            raise ValueError(f"Conflicting credentials: {canonical} and its aliases")
        if supplied:
            values[canonical] = supplied.pop()
    return values


def load_settings(env_file: Path | None = None) -> Settings:
    # A bootstrap file is read only by explicit setup commands, never by services.
    values = dict(dotenv_values(env_file, interpolate=False)) if env_file else {}
    values.update(os.environ)
    values = normalize_values(values)
    fields = {field: values[name] for name, field in ENV_FIELDS.items() if values.get(name)}
    settings = Settings(**fields)
    policy = tomllib.loads(settings.config_file.read_text())
    return settings.model_copy(update={"policy": policy})


@lru_cache
def get_settings() -> Settings:
    return load_settings()


def write_environment(path: Path, values: dict):
    # Compatible with both systemd EnvironmentFile and dotenv without interpolation.
    entries = []
    for key, value in values.items():
        if value:
            if any(character in value for character in ("\x00", "\n", "\r")):
                raise ValueError("Multiline credentials are not supported")
            entries.append(f"{key}={json.dumps(value, ensure_ascii=False)}\n")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".credentials-")
    with os.fdopen(descriptor, "w") as out:
        out.writelines(entries)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
