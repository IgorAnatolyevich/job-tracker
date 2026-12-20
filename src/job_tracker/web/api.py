"""The dashboard's JSON API over the services, with no HTTP in it.

Reading is open to the page; the only writes are moving an application to another status
and undoing that, through the same services and rules as the MCP tools.
"""

import json
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

from ..domain.statuses import Status
from ..services import Tracker
from .errors import HttpError

_APPLICATIONS = "/api/applications/"

type Json = dict[str, Any]


def parse_body(raw: bytes) -> Json:
    """A write's body: a JSON object."""
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError) as exc:
        raise HttpError(HTTPStatus.BAD_REQUEST, "body is not valid JSON") from exc
    if not isinstance(body, dict):
        raise HttpError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
    return body


def _app_id(path: str, suffix: str = "") -> int | None:
    """The id in ``/api/applications/{id}{suffix}``, or None if the path has another shape."""
    if not (path.startswith(_APPLICATIONS) and path.endswith(suffix)):
        return None
    middle = path[len(_APPLICATIONS) : len(path) - len(suffix)]
    return int(middle) if middle.isdigit() else None


def _status(value: object) -> Status:
    if isinstance(value, str) and value in Status.__members__.values():
        return Status(value)
    raise HttpError(HTTPStatus.BAD_REQUEST, f"unknown status: {value!r}")


@dataclass(frozen=True)
class Api:
    """The dashboard's requests, answered through the services."""

    tracker: Tracker
    demo: bool
    token: str | None  # None: the dashboard is read-only

    def get(self, path: str) -> Json:
        if path == "/api/dashboard":
            return self.dashboard()
        if (app_id := _app_id(path)) is not None:
            return self.tracker.applications.details(app_id).model_dump(mode="json")
        raise HttpError(HTTPStatus.NOT_FOUND, "Not found")

    def post(self, path: str, body: Json) -> Json:
        if (app_id := _app_id(path, "/status")) is not None:
            return self.move(app_id, body)
        if (app_id := _app_id(path, "/undo")) is not None:
            return self.undo(app_id, body)
        raise HttpError(HTTPStatus.NOT_FOUND, "Not found")

    def dashboard(self) -> Json:
        """Everything the page shows, and the token its writes must carry."""
        tracker = self.tracker
        return {
            "demo": self.demo,
            "read_only": self.token is None,
            "token": self.token,
            "summary": tracker.reminders.daily_summary().model_dump(mode="json"),
            "board": tracker.reminders.board().model_dump(mode="json"),
            "analytics": tracker.reports.analytics().model_dump(mode="json"),
        }

    def move(self, app_id: int, body: Json) -> Json:
        """``{"status"}``: move the application there."""
        moved = self.tracker.applications.change_status(app_id, _status(body.get("status")))
        return moved.model_dump(mode="json")

    def undo(self, app_id: int, body: Json) -> Json:
        """``{"from", "to"}``: undo that change, if it is still the latest one."""
        expected = None
        if "from" in body or "to" in body:
            expected = (_status(body.get("from")), _status(body.get("to")))
        undone = self.tracker.applications.undo_status_change(app_id, expected=expected)
        return undone.model_dump(mode="json")
