"""Domain models and the rules that belong to the data itself."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from .statuses import TERMINAL_STATUSES, Status
from .urls import clean_url


class PostingStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class InterviewKind(StrEnum):
    HR = "hr"  # recruiter or HR screen
    TECHNICAL = "technical"  # coding, system design, technical discussion
    TAKE_HOME = "take_home"  # test assignment
    FINAL = "final"  # final round, hiring manager, team fit
    OTHER = "other"


class InterviewOutcome(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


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


class Interview(BaseModel):
    id: int
    application_id: int
    scheduled_at: datetime = Field(description="Start, in the user's local time")
    duration_minutes: int | None
    kind: InterviewKind
    with_whom: str | None = Field(description="Interviewers: names, roles")
    location: str | None = Field(description="Call link, phone or address")
    outcome: InterviewOutcome
    notes: str | None = Field(description="How it went, questions asked, what comes next")
    created_at: datetime
    updated_at: datetime


class InterviewWithApplication(BaseModel):
    interview: Interview
    company: str
    role: str
    status: Status = Field(description="The application's current status")


class ApplicationDetails(BaseModel):
    application: Application
    notes: list[Note]
    history: list[StatusChange]
    interviews: list[Interview]


class SkippedItem(BaseModel):
    index: int = Field(description="Position of the item in the list that was passed")
    reason: str


class ImportResult(BaseModel):
    created: list[Application] = Field(default_factory=list)
    skipped: list[SkippedItem] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def created_count(self) -> int:
        return len(self.created)
