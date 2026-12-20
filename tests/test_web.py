"""The dashboard server: read only, local only, and safe with stored text."""

import http.client
import json
import threading
from collections.abc import Iterator

import pytest

from job_tracker.demo import fill_demo
from job_tracker.services import Tracker
from job_tracker.storage import Storage
from job_tracker.web import DashboardServer

from .conftest import FakeClock


@pytest.fixture
def server(storage: Storage, clock: FakeClock) -> Iterator[DashboardServer]:
    fill_demo(storage, now=clock.now)
    with DashboardServer(Tracker.create(storage, clock), port=0, demo=True) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        yield srv
        srv.shutdown()
        thread.join(5)


def request(
    srv: DashboardServer, path: str, *, method: str = "GET", host: str | None = None
) -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.putrequest(method, path, skip_host=True)
    conn.putheader("Host", f"127.0.0.1:{srv.port}" if host is None else host)
    conn.putheader("Content-Length", "0")
    conn.endheaders()
    response = conn.getresponse()
    response.read_body = response.read()  # type: ignore[attr-defined]
    conn.close()
    return response


def body(response: http.client.HTTPResponse) -> bytes:
    return response.read_body  # type: ignore[attr-defined, no-any-return]


@pytest.mark.parametrize(
    ("path", "kind"),
    [("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")],
)
def test_serves_the_page_with_a_strict_policy(
    server: DashboardServer, path: str, kind: str
) -> None:
    response = request(server, path)
    assert response.status == 200
    assert response.getheader("Content-Type", "").startswith(kind)
    policy = response.getheader("Content-Security-Policy", "")
    assert "default-src 'none'" in policy and "script-src 'self'" in policy
    assert "unsafe-inline" not in policy
    assert response.getheader("X-Content-Type-Options") == "nosniff"
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_the_page_has_no_inline_script_and_never_parses_stored_text_as_html(
    server: DashboardServer,
) -> None:
    page = body(request(server, "/")).decode()
    assert "<script>" not in page and "onclick=" not in page
    script = body(request(server, "/app.js")).decode()
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script


def test_dashboard_data(server: DashboardServer) -> None:
    data = json.loads(body(request(server, "/api/dashboard")))
    assert data["demo"] is True
    assert data["summary"]["interviews_soon"][0]["company"] == "Initech"
    items = data["board"]["items"]
    assert len(items) == 25
    quiet = [i["quiet_days"] for i in items]
    assert quiet == sorted(quiet, reverse=True)
    initech = next(i for i in items if i["application"]["company"] == "Initech")
    assert initech["next_interview"]["kind"] == "technical"
    assert data["analytics"]["total"]["offers"] == 1


def test_application_details_and_unknown_ids(server: DashboardServer) -> None:
    items = json.loads(body(request(server, "/api/dashboard")))["board"]["items"]
    globex = next(i["application"]["id"] for i in items if i["application"]["company"] == "Globex")
    details = json.loads(body(request(server, f"/api/applications/{globex}")))
    assert details["application"]["status"] == "offer"
    assert len(details["interviews"]) == 3
    assert request(server, "/api/applications/9999").status == 404
    assert request(server, "/api/applications/abc").status == 404
    assert request(server, "/../pyproject.toml").status == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_nothing_can_be_changed(server: DashboardServer, method: str) -> None:
    response = request(server, "/api/dashboard", method=method)
    assert response.status == 405
    assert response.getheader("Allow") == "GET, HEAD"


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "127.0.0.1", ""])
def test_other_host_names_are_refused_against_dns_rebinding(
    server: DashboardServer, host: str
) -> None:
    response = request(server, "/api/dashboard", host=host)
    assert response.status == 403
    assert b"Initech" not in body(response)


def test_localhost_by_name_is_accepted(server: DashboardServer) -> None:
    assert request(server, "/api/dashboard", host=f"localhost:{server.port}").status == 200


def test_listens_on_the_loopback_address_only(server: DashboardServer) -> None:
    assert server.server_address[0] == "127.0.0.1"


def test_a_taken_port_falls_back_to_a_free_one(storage: Storage, clock: FakeClock) -> None:
    tracker = Tracker.create(storage, clock)
    with (
        DashboardServer(tracker, port=0) as first,
        DashboardServer(tracker, port=first.port) as second,
    ):
        assert second.port != first.port
