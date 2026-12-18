from datetime import date

import pytest
from pydantic import ValidationError

from job_tracker.models import (
    OPEN_STATUSES,
    TERMINAL_STATUSES,
    NewApplication,
    Status,
    norm_key,
)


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


def test_norm_key_ignores_case_and_extra_whitespace_including_cyrillic() -> None:
    assert norm_key("  Яндекс   Go ") == norm_key("яндекс go")


def test_status_groups_are_consistent() -> None:
    assert TERMINAL_STATUSES.isdisjoint(OPEN_STATUSES)
    assert set(Status) == TERMINAL_STATUSES | OPEN_STATUSES
