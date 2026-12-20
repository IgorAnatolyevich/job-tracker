"""The dashboard's HTTP server: a page, its script and style, and two JSON endpoints.

Read only by construction: only GET and HEAD are answered and the handlers call read
methods of the services. Safety for a server holding personal data:

- it listens on 127.0.0.1 only, so other machines cannot reach it;
- the Host header must name that address, which stops DNS rebinding (a web page making
  the browser send requests to this server under its own domain);
- no CORS headers, so other sites cannot read the responses;
- a strict Content-Security-Policy and no inline script; the page builds every element
  with textContent, so stored text (copied from postings and emails) is never run as HTML.
"""

import contextlib
import json
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, ClassVar
from urllib.parse import urlsplit

from ..domain.errors import NotFoundError
from ..services import Tracker

DEFAULT_PORT = 8765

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


def _static(name: str) -> bytes:
    return resources.files(__package__).joinpath("static", name).read_bytes()


class _Handler(BaseHTTPRequestHandler):
    server: "DashboardServer"
    server_version = "job-tracker"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    _ALLOWED: ClassVar[tuple[str, ...]] = ("GET", "HEAD")

    def do_GET(self) -> None:
        self._respond(head=False)

    def do_HEAD(self) -> None:
        self._respond(head=True)

    def _reject_method(self) -> None:
        self._send(
            HTTPStatus.METHOD_NOT_ALLOWED,
            b"",
            "text/plain",
            head=False,
            extra={"Allow": ", ".join(self._ALLOWED)},
        )

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject_method

    def _respond(self, *, head: bool) -> None:
        if not self.server.host_allowed(self.headers.get("Host")):
            self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain", head=head)
            return
        path = urlsplit(self.path).path
        if path in _STATIC:
            name, content_type = _STATIC[path]
            self._send(HTTPStatus.OK, _static(name), content_type, head=head)
            return
        try:
            data = self._api(path)
        except NotFoundError as exc:
            self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)}, head=head)
            return
        if data is None:
            self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain", head=head)
            return
        self._json(HTTPStatus.OK, data, head=head)

    def _api(self, path: str) -> dict[str, Any] | None:
        tracker = self.server.tracker
        if path == "/api/dashboard":
            return {
                "demo": self.server.demo,
                "summary": tracker.reminders.daily_summary().model_dump(mode="json"),
                "board": tracker.reports.board().model_dump(mode="json"),
                "analytics": tracker.reports.analytics().model_dump(mode="json"),
            }
        prefix = "/api/applications/"
        if path.startswith(prefix) and path[len(prefix) :].isdigit():
            app_id = int(path[len(prefix) :])
            return tracker.applications.details(app_id).model_dump(mode="json")
        return None

    def _json(self, status: HTTPStatus, data: object, *, head: bool) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", head=head)

    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        *,
        head: bool,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in {**_SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # requests carry no secrets, but the console is no place for a log of them


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port already in use.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, tracker: Tracker, *, port: int = DEFAULT_PORT, demo: bool = False):
        self.tracker = tracker
        self.demo = demo
        try:
            super().__init__(("127.0.0.1", port), _Handler)
        except OSError:
            if port == 0:
                raise
            super().__init__(("127.0.0.1", 0), _Handler)  # taken: any free port
        self.port = self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def host_allowed(self, host: str | None) -> bool:
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}


def serve(
    tracker: Tracker, *, port: int = DEFAULT_PORT, demo: bool = False, open_browser: bool = True
) -> None:
    """Serve the dashboard until interrupted."""
    with DashboardServer(tracker, port=port, demo=demo) as server:
        print(f"Job tracker dashboard: {server.url}  (Ctrl+C to stop)", file=sys.stderr)
        if open_browser:
            webbrowser.open(server.url)
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
