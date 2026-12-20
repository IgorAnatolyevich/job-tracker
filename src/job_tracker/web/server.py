"""The dashboard's HTTP server: the page and its files, and the API (see api.py).

This module is transport only: it reads requests, asks the guard (security.py) whether to
let them through, and sends the answers. ``read_only`` turns the writes off.
"""

import contextlib
import json
import sys
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import urlsplit

from ..domain.errors import TrackerError
from ..services import Tracker
from .api import Api, Json, parse_body
from .errors import HttpError, status_of
from .security import HEADERS, LOOPBACK, Guard

DEFAULT_PORT = 8765
# A refused body is still read up to this size, so that the refusal reaches the client:
# closing a socket with unread data makes Windows reset the connection, and the client would
# see a network error instead of the reason.
MAX_DRAIN = 1 << 20

_STATIC = resources.files(__package__).joinpath("static")
_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}


def _files() -> dict[str, tuple[str, str]]:
    """URL path -> (file under static/, content type). Only these are served."""
    files = {"/": ("index.html", _TYPES[".html"]), "/style.css": ("style.css", _TYPES[".css"])}
    for module in _STATIC.joinpath("js").iterdir():
        if module.name.endswith(".js"):
            files[f"/js/{module.name}"] = (f"js/{module.name}", _TYPES[".js"])
    return files


_FILES = _files()


def _file(name: str) -> bytes:
    return _STATIC.joinpath(*name.split("/")).read_bytes()


class _Handler(BaseHTTPRequestHandler):
    """One request: let the guard check it, then serve a file or ask the API."""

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

    def _reject_method(self) -> None:
        self._discard_body()
        allowed = "GET, HEAD" if self.server.guard.read_only else "GET, HEAD, POST"
        self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", "text/plain", extra={"Allow": allowed})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject_method

    def _handle(self, handler: Callable[[str, bool], None], *, head: bool) -> None:
        if not self.server.guard.host_allowed(self.headers.get("Host")):
            self._discard_body()
            self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain", head=head)
            return
        try:
            handler(urlsplit(self.path).path, head)
        except HttpError as exc:
            self._json(exc.status, {"error": str(exc)}, head=head)
        except TrackerError as exc:
            self._json(status_of(exc), {"error": str(exc)}, head=head)

    def _get(self, path: str, head: bool) -> None:
        if path in _FILES:
            name, content_type = _FILES[path]
            self._send(HTTPStatus.OK, _file(name), content_type, head=head)
        else:
            self._json(HTTPStatus.OK, self.server.api.get(path), head=head)

    def _post(self, path: str, head: bool) -> None:
        raw = self._read_body()
        self.server.guard.check_write(self.headers, len(raw))
        self._json(HTTPStatus.OK, self.server.api.post(path, parse_body(raw)), head=head)

    # -- bodies --------------------------------------------------------------------------

    def _content_length(self) -> int | None:
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None

    def _read_body(self) -> bytes:
        """The whole body, read before anything is refused (see MAX_DRAIN)."""
        length = self._content_length()
        if length is None or not 0 <= length <= MAX_DRAIN:
            self.close_connection = True  # too big to read just to refuse it
            raise HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
        return self.rfile.read(length)

    def _discard_body(self) -> None:
        """Read and drop the body of a refused request, then close the connection."""
        self.close_connection = True
        length = self._content_length()
        if length is not None and 0 < length <= MAX_DRAIN:
            self.rfile.read(length)

    # -- sending -------------------------------------------------------------------------

    def _json(self, status: HTTPStatus, data: Json, *, head: bool) -> None:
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
        for name, value in {**HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # the console is no place for a log of someone's job search


class DashboardServer(ThreadingHTTPServer):
    """The dashboard on the loopback address, with its guard and API."""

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
        try:
            super().__init__((LOOPBACK, port), _Handler)
        except OSError:
            if port == 0:
                raise
            super().__init__((LOOPBACK, 0), _Handler)  # taken: any free port
        self.port = self.server_address[1]
        self.guard = Guard(self.port, read_only=read_only)
        self.api = Api(tracker, demo=demo, token=self.guard.token)

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK}:{self.port}/"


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
