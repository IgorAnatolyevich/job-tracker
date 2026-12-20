"""Cleaning job links and telling which job board they come from."""

import pytest

from job_tracker.domain.urls import clean_url, detect_source

LINKEDIN_NOISY = (
    "https://www.linkedin.com/jobs/view/4000000001/?trackingId=kwFP3Lpab4ubjkGT6tcNng%3D%3D"
    "&eBP=NOT_ELIGIBLE_FOR_CHARGING&openBottomSheet=true&isJobSearch=true"
    "&ebsKey=JobDetailBottomSheet4000000001&ebsNS=MemoryNamespace"
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (LINKEDIN_NOISY, "https://linkedin.com/jobs/view/4000000001"),
        (
            "https://www.example-jobs.com/job/12345/senior-backend-engineer-remote/"
            "?utm_source=chatgpt.com",
            "https://example-jobs.com/job/12345/senior-backend-engineer-remote",
        ),
        # gh_jid identifies the posting and must survive, gh_src is tracking.
        (
            "https://careers.example.com/job?gh_jid=1000000001&utm_source=chatgpt.com",
            "https://careers.example.com/job?gh_jid=1000000001",
        ),
        (
            "https://job-boards.greenhouse.io/acme/jobs/1000000002"
            "?gh_jid=1000000002&gh_src=ipsyw4ei3us",
            "https://job-boards.greenhouse.io/acme/jobs/1000000002?gh_jid=1000000002",
        ),
        ("  HTTPS://Example.COM/Jobs/1/#apply ", "https://example.com/Jobs/1"),
        ("https://user:secret@example.com/a", "https://example.com/a"),
        ("https://example.com:8443/a?page=2", "https://example.com:8443/a?page=2"),
        ("http://[::1]:8080/job/", "http://[::1]:8080/job"),
        ("http://[2001:DB8::1]/job", "http://[2001:db8::1]/job"),
    ],
)
def test_clean_url(raw: str, expected: str) -> None:
    assert clean_url(raw) == expected


def test_clean_url_is_idempotent() -> None:
    once = clean_url(LINKEDIN_NOISY)
    assert clean_url(once) == once


def test_same_posting_with_different_noise_cleans_to_the_same_url() -> None:
    a = clean_url("https://www.linkedin.com/jobs/view/42/?trackingId=aaa")
    b = clean_url("https://linkedin.com/jobs/view/42/?eBP=bbb&utm_source=x")
    assert a == b


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not a url",
        "ftp://example.com/x",
        "https://",
        "//example.com",
        "https://example.com:abc/x",
        "http://[::1/x",
    ],
)
def test_clean_url_rejects_non_http_urls(raw: str) -> None:
    with pytest.raises(ValueError, match="not a valid http"):
        clean_url(raw)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://linkedin.com/jobs/view/1", "linkedin"),
        ("https://job-boards.eu.greenhouse.io/globex/jobs/1", "greenhouse"),
        ("https://jobs.workable.com/view/abc", "workable"),
        ("https://acme.recruitee.com/o/backend-developer", "recruitee"),
        ("https://careers.example.com/job?gh_jid=1", "greenhouse"),
        ("https://northwind.example/career/backend-developer", "other"),
        # a look-alike domain must not match
        ("https://notlinkedin.com/jobs/view/1", "other"),
    ],
)
def test_detect_source(url: str, expected: str) -> None:
    assert detect_source(url) == expected


def test_query_parameters_are_sorted_so_reordered_links_match() -> None:
    a = clean_url("https://x.com/job?team=2&id=1&utm_source=mail")
    assert a == clean_url("https://x.com/job?id=1&team=2") == "https://x.com/job?id=1&team=2"
