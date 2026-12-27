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
    # Recorded as "created by" on requests that a script makes, without anyone signed in.
    user: str = Field(default_factory=getpass.getuser)
    timezone: str = "Asia/Kolkata"

    # The one Super Admin, made on the first start. With no password set here, a random one
    # is written to first_login.txt in the data folder.
    super_admin_email: str = "superadmin@finvesco.com"
    super_admin_password: str | None = None
    captcha: bool = True  # switched off only in automated tests
    secure_cookies: bool = False  # set to true wherever the site is served over HTTPS
    session_hours: int = 12
    max_wrong_passwords: int = 5
    lock_minutes: int = 30

    # Sharing the app with other people: the names it may be reached by (["*"] for any), and
    # the built web pages (frontend/dist) for the API to serve itself, so one program is enough.
    allowed_hosts: list[str] = ["127.0.0.1", "localhost", "testserver"]
    web_dir: Path | None = None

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
