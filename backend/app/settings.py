import getpass
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Every value can be overridden with a STATEMENTLENS_<NAME> environment variable."""

    model_config = SettingsConfigDict(env_prefix="STATEMENTLENS_")

    data_dir: Path = BACKEND_DIR / "data"
    database_url: str | None = None
    # There is no login. This name is recorded as "created by" on new requests.
    user: str = Field(default_factory=getpass.getuser)
    timezone: str = "Asia/Kolkata"

    max_files: int = 12
    max_total_bytes: int = 30 * 1024 * 1024
    max_job_attempts: int = 3

    registry_csv: Path = BACKEND_DIR.parent / "data" / "fip_registry.csv"
    parser_config: Path = BACKEND_DIR / "config" / "parsers.toml"

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir / 'statementlens.db'}"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)
