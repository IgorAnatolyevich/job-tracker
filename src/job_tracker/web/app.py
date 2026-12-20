"""The dashboard's HTTP server: a page, its script and style, and a small JSON API.

Reading is open to the page; the only writes are moving an application to another status
and undoing that, through the same services and rules as the MCP tools. ``read_only``
turns the writes off. Safety for a server holding personal data:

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

import contextlib
import json
import secrets
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import urlsplit

from ..domain.errors import InvalidInputError, NotAllowedError, NotFoundError, TrackerError
from ..domain.statuses import Status
from ..services import Tracker

DEFAULT_PORT = 8765
# The loopback address the dashboard listens on, and the names a browser may use for it.
LOOPBACK = "127.0.0.1"
_LOCAL_NAMES = (LOOPBACK, "localhost")
MAX_BODY = 4096
# A refused body is still read up to this size, so the refusal reaches the client.
MAX_DRAIN = 1 << 20

_STATIC: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}

_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

_ERROR_STATUS: list[tuple[type[TrackerError], HTTPStatus]] = [
    (NotFoundError, HTTPStatus.NOT_FOUND),
    (NotAllowedError, HTTPStatus.CONFLICT),
    (InvalidInputError, HTTPStatus.BAD_REQUEST),
]


class _HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _static(name: str) -> bytes:
    return resources.files(__package__).joinpath("static", name).read_bytes()


def _app_id(path: str, prefix: str, suffix: str = "") -> int | None:
    """The id in ``{prefix}{id}{suffix}``, or None if the path has another shape."""
    if not (path.startswith(prefix) and path.endswith(suffix)):
        return None
    middle = path[len(prefix) : len(path) - len(suffix)]
    return int(middle) if middle.isdigit() else None


def _status(value: object) -> Status:
    if isinstance(value, str) and value in Status.__members__.values():
        return Status(value)
    raise _HttpError(HTTPStatus.BAD_REQUEST, f"unknown status: {value!r}")


class _Handler(BaseHTTPRequestHandler):
    server: "DashboardServer"
    server_version = "job-tracker"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._handle(self._get, head=False)

    def do_HEAD(self) -> None:
        self._handle(self._get, head=True)

    def do_POST(self) -> None:
        self._handle(self._post, head=False)

    def _discard_body(self) -> None:
        """Read and drop a request body before refusing it, then close the connection.

        Closing with unread data makes Windows reset the connection, so the client would
        see a network error instead of the refusal.
        """
        self.close_connection = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= MAX_DRAIN:
            self.rfile.read(length)

    def _reject_method(self) -> None:
        self._discard_body()
        allowed = "GET, HEAD" if self.server.read_only else "GET, HEAD, POST"
        self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", "text/plain", extra={"Allow": allowed})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject_method

    def _handle(self, handler: Any, *, head: bool) -> None:
        if not self.server.host_allowed(self.headers.get("Host")):
            self._discard_body()
            self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain", head=head)
            return
        try:
            handler(urlsplit(self.path).path, head=head)
        except _HttpError as exc:
            self._json(exc.status, {"error": str(exc)}, head=head)
        except TrackerError as exc:
            status = next(
                (code for kind, code in _ERROR_STATUS if isinstance(exc, kind)),
                HTTPStatus.BAD_REQUEST,
            )
            self._json(status, {"error": str(exc)}, head=head)

    # -- reading -------------------------------------------------------------------------

    def _get(self, path: str, *, head: bool) -> None:
        if path in _STATIC:
            name, content_type = _STATIC[path]
            self._send(HTTPStatus.OK, _static(name), content_type, head=head)
            return
        tracker = self.server.tracker
        if path == "/api/dashboard":
            data: dict[str, Any] = {
                "demo": self.server.demo,
                "read_only": self.server.read_only,
                "token": None if self.server.read_only else self.server.token,
                "summary": tracker.reminders.daily_summary().model_dump(mode="json"),
                "board": tracker.reminders.board().model_dump(mode="json"),
                "analytics": tracker.reports.analytics().model_dump(mode="json"),
            }
            self._json(HTTPStatus.OK, data, head=head)
            return
        app_id = _app_id(path, "/api/applications/")
        if app_id is None:
            raise _HttpError(HTTPStatus.NOT_FOUND, "Not found")
        details = tracker.applications.details(app_id).model_dump(mode="json")
        self._json(HTTPStatus.OK, details, head=head)

    # -- writing -------------------------------------------------------------------------

    def _post(self, path: str, *, head: bool) -> None:
        body = self._checked_body()
        applications = self.server.tracker.applications
        if (app_id := _app_id(path, "/api/applications/", "/status")) is not None:
            moved = applications.change_status(app_id, _status(body.get("status")))
            self._json(HTTPStatus.OK, moved.model_dump(mode="json"), head=head)
        elif (app_id := _app_id(path, "/api/applications/", "/undo")) is not None:
            expected = None
            if "from" in body or "to" in body:
                expected = (_status(body.get("from")), _status(body.get("to")))
            undone = applications.undo_status_change(app_id, expected=expected)
            self._json(HTTPStatus.OK, undone.model_dump(mode="json"), head=head)
        else:
            raise _HttpError(HTTPStatus.NOT_FOUND, "Not found")

    def _checked_body(self) -> dict[str, Any]:
        """The JSON body of a write, after the checks that it comes from the dashboard.

        The body is read before anything is refused: closing a socket with unread data makes
        Windows reset the connection, and the client would see a network error instead of
        the reason.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_DRAIN:
            self.close_connection = True  # too big to read just to refuse it
            raise _HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
        raw = self.rfile.read(length)
        if self.server.read_only:
            raise _HttpError(HTTPStatus.FORBIDDEN, "the dashboard was started read-only")
        if self.headers.get("Origin") not in self.server.origins:
            raise _HttpError(HTTPStatus.FORBIDDEN, "request from another site")
        token = self.headers.get("X-Tracker-Token") or ""
        if not secrets.compare_digest(token.encode(), self.server.token.encode()):
            raise _HttpError(HTTPStatus.FORBIDDEN, "missing or wrong token: reload the page")
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if content_type != "application/json":
            raise _HttpError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send JSON")
        if length > MAX_BODY:
            raise _HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, UnicodeDecodeError) as exc:
            raise _HttpError(HTTPStatus.BAD_REQUEST, "body is not valid JSON") from exc
        if not isinstance(body, dict):
            raise _HttpError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
        return body

    # -- sending -------------------------------------------------------------------------

    def _json(self, status: HTTPStatus, data: object, *, head: bool) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", head=head)

    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        *,
        head: bool = False,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        for name, value in {**_SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # the console is no place for a log of someone's job search


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port already in use.
    allow_reuse_address = sys.platform != "win32"

    def __init__(
        self,
        tracker: Tracker,
        *,
        port: int = DEFAULT_PORT,
        demo: bool = False,
        read_only: bool = False,
    ) -> None:
        self.tracker = tracker
        self.demo = demo
        self.read_only = read_only
        self.token = secrets.token_urlsafe(32)
        try:
            super().__init__((LOOPBACK, port), _Handler)
        except OSError:
            if port == 0:
                raise
            super().__init__((LOOPBACK, 0), _Handler)  # taken: any free port
        self.port = self.server_address[1]
        self.hosts = {f"{name}:{self.port}" for name in _LOCAL_NAMES}
        self.origins = {f"http://{host}" for host in self.hosts}

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK}:{self.port}/"

    def host_allowed(self, host: str | None) -> bool:
        return host in self.hosts


def serve(
    tracker: Tracker,
    *,
    port: int = DEFAULT_PORT,
    demo: bool = False,
    read_only: bool = False,
    open_browser: bool = True,
) -> None:
    """Serve the dashboard until interrupted."""
    with DashboardServer(tracker, port=port, demo=demo, read_only=read_only) as server:
        print(f"Job tracker dashboard: {server.url}  (Ctrl+C to stop)", file=sys.stderr)
        if open_browser:
            webbrowser.open(server.url)
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
