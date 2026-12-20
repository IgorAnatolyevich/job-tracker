"""Follow-ups, the daily summary, applications gone quiet."""

from typing import Any

from ...domain.reminders import DEFAULT_QUIET_DAYS
from ...services.reminders import ReminderService
from .base import ToolSet, dump


class ReminderTools(ToolSet):
    """Tools for what needs attention: follow-ups, the day, ghosting."""

    def __init__(self, reminders: ReminderService) -> None:
        self._reminders = reminders

    def follow_ups_due(self, within_days: int = 0) -> list[dict[str, Any]]:
        """Open applications whose follow-up date is today or earlier (or within N days)."""
        return [dump(app) for app in self._reminders.follow_ups_due(within_days)]

    def daily_summary(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> dict[str, Any]:
        """What needs attention today: follow-ups due (overdue included), conversations under
        way (screening, interview, offer) with days since the last news, and applications
        with no news for quiet_days or more, which may be ghosting.

        Pick quiet_days from the data when it helps: response_analytics shows how many days
        replies usually take.
        """
        return dump(self._reminders.daily_summary(quiet_days))

    def mark_ghosted(
        self, quiet_days: int = DEFAULT_QUIET_DAYS, application_ids: list[int] | None = None
    ) -> dict[str, Any]:
        """Mark applications with no news as ghosted, in two steps.

        Without application_ids it changes nothing and lists the candidates: applied,
        screening or interview with no news for quiet_days or more. Show them to the
        user, then call again with the ids they agreed to. Ids that are no longer candidates
        are skipped with a reason. Each marked application gets a note and loses its
        follow-up date; ghosted is not final, a late reply can still move it on.
        """
        if application_ids is None:
            candidates = self._reminders.ghost_candidates(quiet_days)
            return {"preview": True, "candidates": [dump(q) for q in candidates]}
        return {"preview": False, **dump(self._reminders.mark_ghosted(application_ids, quiet_days))}
