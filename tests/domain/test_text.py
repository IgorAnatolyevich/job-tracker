"""Free text: comparable keys, and the checks of notes and short fields."""

import pytest

from job_tracker.domain.errors import InvalidInputError
from job_tracker.domain.limits import MAX_NOTE_LENGTH
from job_tracker.domain.text import clean_note, clean_text, norm_key, required_note


def test_norm_key_ignores_case_and_extra_whitespace_including_cyrillic() -> None:
    assert norm_key("  Яндекс   Go ") == norm_key("яндекс go")


def test_norm_key_treats_yo_as_ye() -> None:
    assert norm_key("Ёлка Счёт") == norm_key("елка счет")


def test_clean_text_strips_and_blank_means_none() -> None:
    assert clean_text("  Zoom  ", "location", 10) == "Zoom"
    assert clean_text("   ", "location", 10) is None
    assert clean_text(None, "location", 10) is None


def test_clean_text_refuses_text_over_the_limit_by_name() -> None:
    with pytest.raises(InvalidInputError, match="location is longer than 3"):
        clean_text("abcd", "location", 3)


def test_a_note_is_optional_but_one_added_on_its_own_must_say_something() -> None:
    assert clean_note(" ") is None
    assert required_note(" Called them ") == "Called them"
    with pytest.raises(InvalidInputError, match="must not be empty"):
        required_note("  ")
    with pytest.raises(InvalidInputError, match="note is longer"):
        required_note("x" * (MAX_NOTE_LENGTH + 1))
