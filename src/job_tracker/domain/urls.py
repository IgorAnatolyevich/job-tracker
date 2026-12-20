"""URL cleaning and job-board detection.

Job links copied from browsers and chat assistants carry a lot of tracking noise
(``trackingId``, ``utm_source=...``). Cleaning them on the way in keeps the database tidy
and makes the same posting recognizable when it is added twice.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Query parameters that only exist for tracking. Parameters that identify the posting itself,
# such as Greenhouse's ``gh_jid``, are intentionally NOT listed here.
_TRACKING_PARAMS = frozenset(
    {
        "trackingid",
        "ebp",
        "openbottomsheet",
        "isjobsearch",
        "ebskey",
        "ebsns",
        "gh_src",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "refid",
        "trk",
    }
)
_TRACKING_PREFIXES = ("utm_",)

LINKEDIN_DOMAIN = "linkedin.com"

_BOARDS = (
    (LINKEDIN_DOMAIN, "linkedin"),
    ("greenhouse.io", "greenhouse"),
    ("workable.com", "workable"),
    ("recruitee.com", "recruitee"),
)


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in _TRACKING_PARAMS or lowered.startswith(_TRACKING_PREFIXES)


def clean_url(raw: str) -> str:
    """Return a canonical form of a job posting URL.

    - only http(s) URLs are accepted
    - host is lower-cased and a leading ``www.`` is removed
    - credentials, fragments and trailing slashes are dropped
    - tracking parameters are removed and the rest sorted, so the same posting linked with
      its parameters in another order is recognized; LinkedIn job pages lose the whole query
    """
    raw = raw.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:  # e.g. a non-numeric port or a broken IPv6 literal
        raise ValueError(f"not a valid http(s) URL: {raw!r}") from None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    if scheme not in {"http", "https"} or not host:
        raise ValueError(f"not a valid http(s) URL: {raw!r}")

    if ":" in host:  # IPv6 literals keep their brackets
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    path = parts.path.rstrip("/")

    if _host_matches(host, LINKEDIN_DOMAIN) and path.startswith("/jobs/view/"):
        query = ""
    else:
        kept = sorted(
            (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking(k)
        )
        query = urlencode(kept)

    return urlunsplit((scheme, netloc, path, query, ""))


def detect_source(url: str) -> str:
    """Guess the job board from a URL: linkedin, greenhouse, workable, recruitee or other."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    for domain, name in _BOARDS:
        if _host_matches(host, domain):
            return name
    # Company career pages embedding Greenhouse use a gh_jid parameter.
    if any(k.lower() == "gh_jid" for k, _ in parse_qsl(parts.query)):
        return "greenhouse"
    return "other"
