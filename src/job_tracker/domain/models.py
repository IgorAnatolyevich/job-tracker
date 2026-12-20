"""Domain models and the rules that belong to the data itself."""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .limits import (
    MAX_INTERVIEW_FIELD_LENGTH,
    MAX_INTERVIEW_MINUTES,
    MAX_NAME_LENGTH,
    MAX_NOTE_LENGTH,
    MAX_TAG_LENGTH,
    MAX_TAGS,
    MAX_URL_LENGTH,
)
from .statuses import TERMINAL_STATUSES, Status
from .text import norm_key
from .urls import clean_url


class PostingStatus(StrEnum):
    """Whether the job posting is still open, as last checked."""

    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class InterviewKind(StrEnum):
    """What a meeting is; the kind tells how far the application got."""

    HR = "hr"  # recruiter or HR screen
    TECHNICAL = "technical"  # coding, system design, technical discussion
    TAKE_HOME = "take_home"  # test assignment
    FINAL = "final"  # final round, hiring manager, team fit
    OTHER = "other"


class InterviewOutcome(StrEnum):
    """Whether a meeting is still ahead, took place or was called off."""

    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


def normalize_tags(tags: list[str]) -> list[str]:
    """Tags as keys, without duplicates or blanks, within the limits."""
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

    company: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    role: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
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


class ApplicationDraft(BaseModel):
    """A new application with every value decided, ready to be stored as it is."""

    model_config = ConfigDict(frozen=True)

    company: str
    role: str
    company_key: str = Field(description="norm_key(company), for duplicate checks and search")
    role_key: str = Field(description="norm_key(role)")
    url: str | None
    source: str | None
    applied_on: date | None
    status: Status
    follow_up_on: date | None
    follow_up_auto: bool
    tags: list[str]

    @model_validator(mode="after")
    def _auto_needs_a_date(self) -> "ApplicationDraft":
        if self.follow_up_auto and self.follow_up_on is None:
            raise ValueError("an automatic follow-up needs a date")
        return self


class Application(BaseModel):
    """An application as stored: every value decided, with its timestamps."""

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
    """A free-text note on an application."""

    id: int
    application_id: int
    created_at: datetime
    text: str


class StatusChange(BaseModel):
    """One entry of the status history; ``from_status`` is None on adding."""

    application_id: int
    changed_at: datetime
    from_status: Status | None
    to_status: Status


# The fields of a meeting, with their limits; the free-text ones treat blank as none.
_MEETING_TEXTS = ("with_whom", "location", "notes")
Minutes = Annotated[int, Field(ge=1, le=MAX_INTERVIEW_MINUTES)] | None
ShortText = Annotated[str, Field(max_length=MAX_INTERVIEW_FIELD_LENGTH)] | None
LongText = Annotated[str, Field(max_length=MAX_NOTE_LENGTH)] | None


class NewInterview(BaseModel):
    """Input for scheduling a meeting. Cleans and validates everything it is given.

    ``scheduled_at`` without a timezone is the user's local time; the service decides it.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", frozen=True)

    scheduled_at: datetime
    kind: InterviewKind
    duration_minutes: Minutes = None
    with_whom: ShortText = None
    location: ShortText = None
    notes: LongText = None

    @field_validator(*_MEETING_TEXTS)
    @classmethod
    def _blank_means_none(cls, value: str | None) -> str | None:
        return value or None


class InterviewChanges(BaseModel):
    """Input for changing a meeting: only the fields given change.

    A blank text is a change too: it clears the field.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", frozen=True)

    scheduled_at: datetime | None = None
    kind: InterviewKind | None = None
    duration_minutes: Minutes = None
    with_whom: ShortText = None
    location: ShortText = None
    outcome: InterviewOutcome | None = None
    notes: LongText = None

    @model_validator(mode="after")
    def _something_changes(self) -> "InterviewChanges":
        if not self.changes():
            raise ValueError("nothing to change: give at least one field")
        return self

    def changes(self) -> dict[str, object]:
        """The fields to change, by name; a cleared text is None."""
        return {
            name: (value or None) if name in _MEETING_TEXTS else value
            for name, value in self
            if value is not None
        }


class Interview(BaseModel):
    """A meeting of an application: when, what kind, with whom, how it went."""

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
