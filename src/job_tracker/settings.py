"""Settings from the environment, read once at startup."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .domain.reminders import DEFAULT_FOLLOW_UP_DAYS

# The environment variables the tracker reads, and where its files go by default.
ENV_DB = "JOB_TRACKER_DB"
ENV_FOLLOW_UP_DAYS = "JOB_TRACKER_FOLLOW_UP_DAYS"
DEFAULT_DB_PATH = Path("~") / ".job-tracker" / "tracker.db"
EXPORTS_FOLDER = "exports"
DEMO_EXPORTS_FOLDER = "demo-exports"


def default_db_path(env: Mapping[str, str] = os.environ) -> Path:
    """ENV_DB, or DEFAULT_DB_PATH; ``~`` is expanded."""
    override = env.get(ENV_DB)
    return (Path(override) if override else DEFAULT_DB_PATH).expanduser()


def follow_up_days_from_env(env: Mapping[str, str] = os.environ) -> int | None:
    """ENV_FOLLOW_UP_DAYS: days until the automatic follow-up; 0 turns it off."""
    raw = env.get(ENV_FOLLOW_UP_DAYS)
    if raw is None or not raw.strip():
        return DEFAULT_FOLLOW_UP_DAYS
    try:
        days = int(raw)
    except ValueError:
        raise SystemExit(f"{ENV_FOLLOW_UP_DAYS} must be a whole number, got {raw!r}") from None
    if days < 0:
        raise SystemExit(f"{ENV_FOLLOW_UP_DAYS} must not be negative")
    return days or None


@dataclass(frozen=True)
class Settings:
    """What the environment configures: the database and the follow-up delay."""

    db_path: Path
    follow_up_days: int | None

    @property
    def export_dir(self) -> Path:
        """Exports go next to the database."""
        return self.db_path.parent / EXPORTS_FOLDER

    @property
    def demo_export_dir(self) -> Path:
        """Exports of the demo, kept apart from the real ones."""
        return self.db_path.parent / DEMO_EXPORTS_FOLDER

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Self:
        return cls(db_path=default_db_path(env), follow_up_days=follow_up_days_from_env(env))
