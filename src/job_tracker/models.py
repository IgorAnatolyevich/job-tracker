"""Domain models and the rules that belong to the data itself."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .urls import clean_url


class Status(StrEnum):
    WISHLIST = "wishlist"
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    GHOSTED = "ghosted"
    WITHDRAWN = "withdrawn"


class PostingStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


# Nothing changes once an application is rejected or withdrawn.
TERMINAL_STATUSES = frozenset({Status.REJECTED, Status.WITHDRAWN})
# Everything that is still worth looking at (follow-ups, reminders).
OPEN_STATUSES = frozenset(set(Status) - TERMINAL_STATUSES)
# Statuses that prove the company reacted to the application.
RESPONDED_STATUSES = frozenset({Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.REJECTED})
# Statuses that do not imply the application was sent.
UNSENT_STATUSES = frozenset({Status.WISHLIST, Status.WITHDRAWN})

# The only status changes allowed: forward through the process, or out of it. A wrong change
# is undone (undo_status_change), never "fixed" by moving backwards, so that the history
# stays a true record of what happened and when.
TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.WISHLIST: frozenset(
        {Status.APPLIED, Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.WITHDRAWN}
    ),
    Status.APPLIED: frozenset(
        {
            Status.SCREENING,
            Status.INTERVIEW,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
        }
    ),
    Status.SCREENING: frozenset(
        {Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}
    ),
    Status.INTERVIEW: frozenset({Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}),
    # An offer ends rejected (taken back) or withdrawn (declined).
    Status.OFFER: frozenset({Status.REJECTED, Status.WITHDRAWN}),
    # A late reply brings a ghosted application back into the process.
    Status.GHOSTED: frozenset(
        {Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.WITHDRAWN}
    ),
    Status.REJECTED: frozenset(),
    Status.WITHDRAWN: frozenset(),
}

MAX_TAGS = 20
MAX_TAG_LENGTH = 40
MAX_URL_LENGTH = 2000
MAX_NOTE_LENGTH = 5000


def norm_key(text: str) -> str:
    """Key used for duplicate detection and search.

    Ignores case and runs of whitespace, and treats Russian 'ё' as 'е'.
    """
    return " ".join(text.casefold().replace("ё", "е").split())


def normalize_tags(tags: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for tag in tags:
        value = norm_key(tag)
        if not value:
            continue
        if len(value) > MAX_TAG_LENGTH:
            raise ValueError(f"tag is longer than {MAX_TAG_LENGTH} characters: {value[:20]}...")
        seen.setdefault(value)
    if len(seen) > MAX_TAGS:
        raise ValueError(f"at most {MAX_TAGS} tags are allowed")
    return list(seen)


class NewApplication(BaseModel):
    """Input for creating an application. Cleans and validates everything it is given."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    company: str = Field(min_length=1, max_length=200)
    role: str = Field(min_length=1, max_length=200)
    url: str | None = Field(default=None, max_length=MAX_URL_LENGTH)
    applied_on: date | None = None
    status: Status | None = None
    follow_up_on: date | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def _clean_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return clean_url(value)

    @field_validator("tags", mode="before")
    @classmethod
    def _none_means_no_tags(cls, value: Any) -> Any:
        return [] if value is None else value

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)

    @model_validator(mode="after")
    def _derive_status(self) -> "NewApplication":
        if self.status is None:
            self.status = Status.APPLIED if self.applied_on else Status.WISHLIST
        if self.status is Status.WISHLIST and self.applied_on:
            raise ValueError("a wishlist entry cannot have an application date")
        if self.status in TERMINAL_STATUSES and self.follow_up_on:
            raise ValueError(f"a {self.status.value} application cannot have a follow-up date")
        return self

    @property
    def resolved_status(self) -> Status:
        """The status after defaults were applied; always set once the model is validated."""
        if self.status is None:
            raise RuntimeError("NewApplication was not validated")
        return self.status


class ImportItem(NewApplication):
    """One entry of a bulk import: an application plus its own duplicate override."""

    allow_duplicate: bool = False

    def to_new_application(self) -> NewApplication:
        return NewApplication.model_construct(**self.model_dump(exclude={"allow_duplicate"}))


class Application(BaseModel):
    id: int
    company: str
    role: str
    url: str | None
    source: str | None
    applied_on: date | None
    status: Status
    posting_status: PostingStatus
    last_checked: date | None
    follow_up_on: date | None
    follow_up_auto: bool = Field(
        default=False,
        description="True when the follow-up date was planned automatically. A date set by "
        "hand is never moved automatically.",
    )
    tags: list[str]
    created_at: datetime
    updated_at: datetime


class Note(BaseModel):
    id: int
    application_id: int
    created_at: datetime
    text: str


class StatusChange(BaseModel):
    application_id: int
    changed_at: datetime
    from_status: Status | None
    to_status: Status


class FunnelStats(BaseModel):
    applied: int = Field(description="Applications that were actually sent (have a date)")
    responded: int = Field(
        description="Sent applications that got any reply (screening, interview, offer, rejection)"
    )
    response_rate: float = Field(description="responded / applied, 0.0 when nothing was applied")
    by_status: dict[str, int]
