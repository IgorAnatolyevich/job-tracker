"""Who may talk to the dashboard. It holds personal data, so:

- it listens on 127.0.0.1 only, so other machines cannot reach it;
- the Host header must name that address, which stops DNS rebinding (a web page making
  the browser send requests to this server under its own domain);
- no CORS headers, so other sites cannot read the responses;
- a write must come from this page: its Origin must be this server, it must carry the
  token the page got from /api/dashboard (which other sites cannot read) and be JSON, so
  a form or script on another site cannot change anything (CSRF);
- a strict Content-Security-Policy and no inline script; the page builds every element
  with textContent, so stored text (copied from postings and emails) is never run as HTML.
"""

import secrets
from http import HTTPStatus
from typing import Protocol

from .errors import HttpError

# The loopback address the dashboard listens on, and the names a browser may use for it.
LOOPBACK = "127.0.0.1"
_LOCAL_NAMES = (LOOPBACK, "localhost")
TOKEN_HEADER = "X-Tracker-Token"  # noqa: S105 -- a header name, not a secret
MAX_BODY = 4096

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Headers(Protocol):
    """Request headers, looked up by name."""

    def get(self, name: str, /) -> str | None: ...


class Guard:
    """The checks for one running dashboard: its port, its token, whether it may write."""

    def __init__(self, port: int, *, read_only: bool) -> None:
        self.token = None if read_only else secrets.token_urlsafe(32)
        self._hosts = {f"{name}:{port}" for name in _LOCAL_NAMES}
        self._origins = {f"http://{host}" for host in self._hosts}

    @property
    def read_only(self) -> bool:
        return self.token is None

    def host_allowed(self, host: str | None) -> bool:
        return host in self._hosts

    def check_write(self, headers: Headers, length: int) -> None:
        """Refuse a write that does not come from the dashboard's own page."""
        if self.token is None:
            raise HttpError(HTTPStatus.FORBIDDEN, "the dashboard was started read-only")
        if headers.get("Origin") not in self._origins:
            raise HttpError(HTTPStatus.FORBIDDEN, "request from another site")
        token = headers.get(TOKEN_HEADER) or ""
        if not secrets.compare_digest(token.encode(), self.token.encode()):
            raise HttpError(HTTPStatus.FORBIDDEN, "missing or wrong token: reload the page")
        content_type = (headers.get("Content-Type") or "").split(";")[0].strip()
        if content_type != "application/json":
            raise HttpError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send JSON")
        if length > MAX_BODY:
            raise HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
