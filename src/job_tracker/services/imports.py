"""Importing a search already under way: many applications at once, and when replies came.

Users start tracking mid-search, so their first data is a pasted list, often with answers
already in. Items arrive as raw mappings, not models, on purpose: each one is validated here,
so one bad item is skipped with its reason instead of failing the whole list.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from pydantic import BaseModel, Field, ValidationError, computed_field

from ..domain.errors import (
    DuplicateApplicationError,
    InvalidInputError,
    NotAllowedError,
    TrackerError,
)
from ..domain.models import Application, ImportItem, StatusChange
from ..domain.statuses import RESPONDED_STATUSES, Status
from .applications import ApplicationService
from .context import Service, ServiceContext, localized
from .inputs import format_validation_error
from .limits import MAX_IMPORT_ITEMS


class SkippedItem(BaseModel):
    index: int = Field(description="Position of the item in the list that was passed")
    reason: str
    duplicate_of: int | None = Field(
        default=None, description="Id of the application it duplicates, if that is the reason"
    )


class ImportResult(BaseModel):
    created: list[Application] = Field(default_factory=list)
    skipped: list[SkippedItem] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def created_count(self) -> int:
        return len(self.created)


def _check_reply_date(
    app: Application, history: list[StatusChange], replied_at: datetime, now: datetime
) -> date:
    """Refuse a reply date that does not fit the application; return its application date."""
    first = history[0]
    imported_reply = first.from_status is None and first.to_status in RESPONDED_STATUSES
    if not imported_reply or app.applied_on is None:
        raise NotAllowedError(
            f"application {app.id} did not start out answered, so its history already "
            "shows when replies came"
        )
    if replied_at > now:
        raise InvalidInputError("replied_at is in the future")
    if replied_at.astimezone(now.tzinfo).date() < app.applied_on:
        raise InvalidInputError(
            f"replied_at is before the application date {app.applied_on.isoformat()}"
        )
    if len(history) > 1 and replied_at > history[1].changed_at:
        raise InvalidInputError(
            "replied_at is after the next recorded status change "
            f"({history[1].changed_at.isoformat()})"
        )
    return app.applied_on


class ImportService(Service):
    """Many applications at once, and reply dates for those imported already answered."""

    def __init__(self, ctx: ServiceContext, applications: ApplicationService) -> None:
        super().__init__(ctx)
        self._applications = applications

    @localized
    def add_many(self, items: Sequence[Mapping[str, Any]]) -> ImportResult:
        """Add many applications. Invalid entries and duplicates are skipped with a reason.

        The batch is one transaction: an unexpected error stores nothing at all, so the
        caller never has to guess which entries made it in.
        """
        if len(items) > MAX_IMPORT_ITEMS:
            raise InvalidInputError(
                f"at most {MAX_IMPORT_ITEMS} applications per call; split the list"
            )
        result = ImportResult()
        with self._storage.atomic():
            for index, raw in enumerate(items):
                try:
                    item = ImportItem.model_validate(raw)
                    created = self._applications.add(
                        item.to_new_application(), allow_duplicate=item.allow_duplicate
                    )
                except ValidationError as exc:
                    reason = format_validation_error(exc)
                    result.skipped.append(SkippedItem(index=index, reason=reason))
                except DuplicateApplicationError as exc:
                    result.skipped.append(
                        SkippedItem(index=index, reason=str(exc), duplicate_of=exc.existing_id)
                    )
                except TrackerError as exc:
                    result.skipped.append(SkippedItem(index=index, reason=str(exc)))
                else:
                    result.created.append(created)
        return result

    @localized
    def set_reply_date(self, app_id: int, replied_at: datetime) -> list[StatusChange]:
        """Record when the reply came for an application imported already answered.

        Such an application's history starts directly in its reply status, recorded at import
        time. This splits it into "applied" (on the application date) and the reply (at
        ``replied_at``), so analytics can measure how long the reply took. Returns the new
        history.
        """
        if replied_at.tzinfo is None:
            raise InvalidInputError("replied_at needs a timezone, e.g. 2026-12-14T08:00:00+02:00")
        now = self._ctx.now()
        with self._storage.atomic():
            app = self._storage.applications.get(app_id)
            history = self._storage.history.of(app_id)
            applied_on = _check_reply_date(app, history, replied_at, now)
            applied_at = datetime.combine(applied_on, time(0, 0), tzinfo=now.tzinfo)
            self._storage.history.split_first_change(
                app_id, first_status=Status.APPLIED, first_at=applied_at, second_at=replied_at
            )
            return self._storage.history.of(app_id)
