"""Rules of one application: defaults when added, what a move sets, follow-ups, undo."""

from datetime import date

import pytest

from job_tracker.domain import applications
from job_tracker.domain.errors import NotAllowedError
from job_tracker.domain.models import Application, ApplicationDraft, NewApplication
from job_tracker.domain.statuses import Status

from ..builders import NOW, application, change

TODAY = NOW.date()


def _draft(**fields: object) -> ApplicationDraft:
    new = NewApplication.model_validate({"company": " Acme ", "role": "Java Dev", **fields})
    return applications.draft_application(new, today=TODAY, follow_up_days=7)


def test_a_draft_has_its_keys_source_and_an_automatic_follow_up() -> None:
    draft = _draft(url="https://www.linkedin.com/jobs/view/123/?trk=x", applied_on="2026-12-15")
    assert (draft.company, draft.company_key, draft.role_key) == ("Acme", "acme", "java dev")
    assert draft.source == "linkedin"
    assert (draft.follow_up_on, draft.follow_up_auto) == (date(2026, 12, 22), True)


def test_an_entry_past_the_wishlist_without_a_date_was_sent_today() -> None:
    assert _draft(status="interview").applied_on == TODAY
    assert _draft().applied_on is None  # wishlist


def test_a_follow_up_date_given_by_hand_is_kept_as_such() -> None:
    draft = _draft(applied_on="2026-12-15", follow_up_on="2026-12-30")
    assert (draft.follow_up_on, draft.follow_up_auto) == (date(2026, 12, 30), False)


@pytest.mark.parametrize(
    ("app", "target", "expected"),
    [
        (application(Status.WISHLIST, applied_on=None), Status.APPLIED, TODAY),
        (application(Status.WISHLIST, applied_on=None), Status.INTERVIEW, TODAY),
        (application(Status.WISHLIST, applied_on=None), Status.WITHDRAWN, None),  # never sent
        (application(Status.APPLIED), Status.SCREENING, None),  # sent long ago
    ],
)
def test_the_move_that_sends_an_application_dates_it(
    app: Application, target: Status, expected: date | None
) -> None:
    assert applications.sent_on_after_move(app, target, today=TODAY) == expected


def test_a_finished_application_gets_no_follow_up_but_may_lose_one() -> None:
    applications.check_follow_up_allowed(application(Status.APPLIED), TODAY)
    applications.check_follow_up_allowed(application(Status.REJECTED), None)
    with pytest.raises(NotAllowedError, match="nothing to follow up"):
        applications.check_follow_up_allowed(application(Status.REJECTED), TODAY)


def test_undo_refuses_the_creation_entry_and_a_change_made_meanwhile() -> None:
    added = change(1, NOW, None, Status.APPLIED)
    moved = change(1, NOW, Status.APPLIED, Status.SCREENING)
    applications.check_undo(1, moved, None)
    applications.check_undo(1, moved, (Status.APPLIED, Status.SCREENING))
    with pytest.raises(NotAllowedError, match="no status change to undo"):
        applications.check_undo(1, added, None)
    with pytest.raises(NotAllowedError, match="is now applied -> screening, not applied -> offer"):
        applications.check_undo(1, moved, (Status.APPLIED, Status.OFFER))


def test_undoing_the_move_off_the_wishlist_unsends_the_application() -> None:
    assert applications.undo_unsends(change(1, NOW, Status.WISHLIST, Status.APPLIED))
    assert not applications.undo_unsends(change(1, NOW, Status.APPLIED, Status.SCREENING))
