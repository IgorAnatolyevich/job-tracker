"""The input models: defaults, cleaning and validation of a new application and a meeting."""

from datetime import date

import pytest
from pydantic import ValidationError

from job_tracker.domain.limits import (
    MAX_INTERVIEW_FIELD_LENGTH,
    MAX_INTERVIEW_MINUTES,
    MAX_NOTE_LENGTH,
)
from job_tracker.domain.models import (
    ImportItem,
    InterviewChanges,
    InterviewOutcome,
    NewApplication,
    NewInterview,
)
from job_tracker.domain.statuses import Status


def test_status_defaults_to_applied_when_a_date_is_given() -> None:
    new = NewApplication(company="Acme", role="Dev", applied_on=date(2026, 12, 10))
    assert new.status is Status.APPLIED


def test_status_defaults_to_wishlist_without_a_date() -> None:
    assert NewApplication(company="Acme", role="Dev").status is Status.WISHLIST


def test_explicit_status_is_kept() -> None:
    new = NewApplication(company="Acme", role="Dev", status=Status.REJECTED)
    assert new.status is Status.REJECTED


def test_wishlist_entry_cannot_have_an_application_date() -> None:
    with pytest.raises(ValidationError, match="wishlist"):
        NewApplication(
            company="Acme", role="Dev", status=Status.WISHLIST, applied_on=date(2026, 12, 10)
        )


def test_text_fields_are_stripped_and_must_not_be_empty() -> None:
    assert NewApplication(company="  Acme  ", role=" Dev ").company == "Acme"
    with pytest.raises(ValidationError):
        NewApplication(company="   ", role="Dev")


def test_url_is_cleaned_and_blank_becomes_none() -> None:
    noisy = "https://www.example.com/jobs/1/?utm_source=chatgpt.com"
    assert NewApplication(company="A", role="B", url=noisy).url == "https://example.com/jobs/1"
    assert NewApplication(company="A", role="B", url="  ").url is None


def test_invalid_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not a valid http"):
        NewApplication(company="A", role="B", url="ftp://example.com")


def test_tags_are_normalized_and_deduplicated() -> None:
    new = NewApplication(company="A", role="B", tags=["Remote", " remote ", "", "FinTech"])
    assert new.tags == ["remote", "fintech"]


def test_too_many_or_too_long_tags_are_rejected() -> None:
    with pytest.raises(ValidationError, match="at most"):
        NewApplication(company="A", role="B", tags=[f"t{i}" for i in range(21)])
    with pytest.raises(ValidationError, match="longer than"):
        NewApplication(company="A", role="B", tags=["x" * 41])


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        NewApplication.model_validate({"company": "A", "role": "B", "salary": "secret"})


@pytest.mark.parametrize("final", [Status.REJECTED, Status.WITHDRAWN])
def test_a_finished_entry_cannot_have_a_follow_up_date(final: Status) -> None:
    with pytest.raises(ValidationError, match="cannot have a follow-up"):
        NewApplication(company="A", role="B", status=final, follow_up_on=date(2026, 12, 20))


def test_null_tags_mean_no_tags() -> None:
    assert NewApplication.model_validate({"company": "A", "role": "B", "tags": None}).tags == []


def test_overlong_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="url"):
        NewApplication(company="A", role="B", url="https://example.com/" + "x" * 2000)


def test_import_item_carries_its_duplicate_flag_separately() -> None:
    item = ImportItem.model_validate({"company": "A", "role": "B", "allow_duplicate": "false"})
    assert item.allow_duplicate is False
    new = item.to_new_application()
    assert type(new) is NewApplication
    assert new.resolved_status is Status.WISHLIST


def _meeting(**fields: object) -> NewInterview:
    return NewInterview.model_validate({"scheduled_at": "2026-12-22T15:00", "kind": "hr", **fields})


def test_a_new_meeting_strips_its_texts_and_blank_means_none() -> None:
    meeting = _meeting(with_whom="  Anna ", location="   ")
    assert (meeting.with_whom, meeting.location, meeting.notes) == ("Anna", None, None)


@pytest.mark.parametrize(
    "fields",
    [
        {"duration_minutes": 0},
        {"duration_minutes": MAX_INTERVIEW_MINUTES + 1},
        {"with_whom": "x" * (MAX_INTERVIEW_FIELD_LENGTH + 1)},
        {"notes": "x" * (MAX_NOTE_LENGTH + 1)},
        {"salary": "secret"},
    ],
)
def test_a_new_meeting_refuses_what_does_not_fit(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _meeting(**fields)


def test_changes_list_only_what_is_given_and_a_blank_text_clears() -> None:
    changes = InterviewChanges(location="  ", outcome=InterviewOutcome.COMPLETED)
    assert changes.changes() == {"location": None, "outcome": InterviewOutcome.COMPLETED}


def test_changes_need_something_to_change() -> None:
    with pytest.raises(ValidationError, match="nothing to change"):
        InterviewChanges()
