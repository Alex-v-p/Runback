"""Configuration from the environment, every variable prefixed with `RUNBACK_`."""

from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LibraryMode = Literal["demo", "real"]
DemoLibrary = Literal["mixed-smb", "signal-ridge", "edge-cases", "large"]
JobResource = Literal["scan", "media", "cpu", "ai", "render"]

DATABASE_DRIVER = "postgresql+psycopg://"


class Settings(BaseSettings):
    # hide_input_in_errors: a typo in the environment must not print the database password.
    model_config = SettingsConfigDict(env_prefix="RUNBACK_", hide_input_in_errors=True, frozen=True)

    # No default: a forgotten variable must not quietly turn a real library into a demo.
    mode: LibraryMode
    database_url: SecretStr

    # Mounted read-only. Everything else is a separate writable store.
    sources_root: Path = Path("/sources")
    derived_dir: Path = Path("/data/derived")
    cache_dir: Path = Path("/data/cache")
    scratch_dir: Path = Path("/data/scratch")
    exports_dir: Path = Path("/data/exports")
    # What the owner chose to keep, such as single frames. Not rebuildable, so part of a backup.
    saved_dir: Path = Path("/data/saved")
    # The demo's own volume, for the number of its installation. Written by the demo builder only.
    demo_state_dir: Path = Path("/data/demo-state")
    # Set by compose.real.yaml: a host folder is mounted at `sources_root`, not the demo volume.
    host_sources: bool = False

    # Guards the first-time setup page. Without it, setup stays closed.
    setup_token: SecretStr | None = None
    cookie_secure: bool = True
    # A session ends after this many days without use, and after `session_max_days` in any case.
    session_idle_days: int = Field(default=30, ge=1, le=365)
    session_max_days: int = Field(default=90, ge=1, le=365)
    timezone: str = "Europe/Brussels"

    # Jobs that may run at the same time, per resource class.
    worker_scan: int = Field(default=1, ge=0, le=32)
    worker_media: int = Field(default=2, ge=0, le=32)
    worker_cpu: int = Field(default=2, ge=0, le=32)
    worker_ai: int = Field(default=1, ge=0, le=32)
    worker_render: int = Field(default=1, ge=0, le=32)

    # Exactly one per stack: the libraries share files, so together they would merge content.
    demo_library: DemoLibrary = "mixed-smb"
    # Set by the image: where the bundled demo fixtures are.
    demo_fixtures_dir: Path = Path("/workspace/docs/handover/fixtures")

    @property
    def writable_stores(self) -> dict[str, Path]:
        return {
            "RUNBACK_DERIVED_DIR": self.derived_dir,
            "RUNBACK_CACHE_DIR": self.cache_dir,
            "RUNBACK_SCRATCH_DIR": self.scratch_dir,
            "RUNBACK_EXPORTS_DIR": self.exports_dir,
            "RUNBACK_SAVED_DIR": self.saved_dir,
        }

    @property
    def worker_concurrency(self) -> dict[JobResource, int]:
        return {
            "scan": self.worker_scan,
            "media": self.worker_media,
            "cpu": self.worker_cpu,
            "ai": self.worker_ai,
            "render": self.worker_render,
        }

    @field_validator("setup_token", mode="before")
    @classmethod
    def _empty_token_means_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("database_url")
    @classmethod
    def _require_psycopg(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(DATABASE_DRIVER):
            raise ValueError(f"must start with {DATABASE_DRIVER}")

        return value

    @field_validator("timezone")
    @classmethod
    def _require_known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("is not a known time zone name") from error

        return value

    @model_validator(mode="after")
    def _keep_stores_apart(self) -> Self:
        """Originals must be unreachable from every store the app writes to or cleans up."""
        folders = {
            "RUNBACK_SOURCES_ROOT": self.sources_root,
            "RUNBACK_DEMO_STATE_DIR": self.demo_state_dir,
            **self.writable_stores,
        }

        for (first_name, first), (second_name, second) in combinations(folders.items(), 2):
            if _overlap(first, second):
                raise ValueError(f"{first_name} and {second_name} overlap; give each its own folder")

        return self


def _overlap(first: Path, second: Path) -> bool:
    # Resolving follows symlinks, so a link from a store into the sources is caught as well.
    first = first.resolve()
    second = second.resolve()

    return first.is_relative_to(second) or second.is_relative_to(first)


@lru_cache
def get_settings() -> Settings:
    return Settings()
