"""The dashboard server: local only, writes only from its own page, safe with stored text."""

import http.client
import json
import re
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from job_tracker.demo import fill_demo
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.storage import Storage
from job_tracker.web import DashboardServer

from ..builders import FakeClock

STATIC = Path(__file__).resolve().parents[2] / "src" / "job_tracker" / "web" / "static"
MODULES = sorted((STATIC / "js").glob("*.js"))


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
    srv: DashboardServer,
    path: str,
    *,
    method: str = "GET",
    host: str | None = None,
    headers: dict[str, str] | None = None,
    payload: bytes = b"",
) -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    conn.putheader("Host", f"127.0.0.1:{srv.port}" if host is None else host)
    for name, value in (headers or {}).items():
        conn.putheader(name, value)
    conn.putheader("Content-Length", str(len(payload)))
    conn.endheaders(payload)
    response = conn.getresponse()
    response.read_body = response.read()  # type: ignore[attr-defined]
    conn.close()
    return response


def body(response: http.client.HTTPResponse) -> bytes:
    return response.read_body  # type: ignore[attr-defined, no-any-return]


def app_id(srv: DashboardServer, company: str) -> int:
    items = json.loads(body(request(srv, "/api/dashboard")))["board"]["items"]
    return next(i["application"]["id"] for i in items if i["application"]["company"] == company)


def move(
    srv: DashboardServer,
    path: str,
    data: object = None,
    *,
    origin: str | None = "same",
    key: str | None = "server's",
    content_type: str = "application/json",
) -> http.client.HTTPResponse:
    headers = {"Content-Type": content_type}
    if origin is not None:
        headers["Origin"] = f"http://127.0.0.1:{srv.port}" if origin == "same" else origin
    if key is not None:
        headers["X-Tracker-Token"] = srv.guard.token or "" if key == "server's" else key
    payload = json.dumps(data if data is not None else {}).encode()
    return request(srv, path, method="POST", headers=headers, payload=payload)


def status_of(srv: DashboardServer, company: str) -> str:
    details = json.loads(body(request(srv, f"/api/applications/{app_id(srv, company)}")))
    return str(details["application"]["status"])


@pytest.mark.parametrize(
    ("path", "kind"),
    [("/", "text/html"), ("/js/main.js", "text/javascript"), ("/style.css", "text/css")],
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
    assert MODULES, "no script modules found"
    for module in MODULES:
        script = body(request(server, f"/js/{module.name}")).decode()
        assert "innerHTML" not in script and "insertAdjacentHTML" not in script, module.name


def test_only_the_page_files_are_served(server: DashboardServer) -> None:
    for path in ["/js/../server.py", "/js/missing.js", "/static/index.html", "/js/"]:
        assert request(server, path).status == 404, path


def test_every_module_the_page_imports_exists() -> None:
    names = {m.name for m in MODULES}
    assert "main.js" in names
    for module in MODULES:
        imported = re.findall(r'from "\./([\w-]+\.js)"', module.read_text(encoding="utf-8"))
        assert set(imported) <= names, module.name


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


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_are_refused(server: DashboardServer, method: str) -> None:
    response = request(server, "/api/dashboard", method=method)
    assert response.status == 405
    assert response.getheader("Allow") == "GET, HEAD, POST"
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_the_page_gets_the_token_and_the_rules_decided(server: DashboardServer) -> None:
    data = json.loads(body(request(server, "/api/dashboard")))
    assert data["token"] == server.guard.token and data["read_only"] is False
    items = {i["application"]["company"]: i for i in data["board"]["items"]}
    assert "applied" not in items["Contoso"]["moves"]  # screening only moves forward
    assert items["Contoso"]["moves"][0] == "interview"
    assert data["board"]["columns"][0] == "wishlist"
    assert items["Tailspin Toys"]["attention"] == "stale"


def test_moving_an_application_and_undoing_it(server: DashboardServer) -> None:
    acme = app_id(server, "Acme")
    response = move(server, f"/api/applications/{acme}/status", {"status": "screening"})
    assert response.status == 200, body(response)
    assert json.loads(body(response))["status"] == "screening"
    assert status_of(server, "Acme") == "screening"
    undone = move(server, f"/api/applications/{acme}/undo")
    assert undone.status == 200
    assert json.loads(body(undone))["application"]["status"] == "applied"
    assert status_of(server, "Acme") == "applied"


def test_undo_takes_back_only_the_change_the_page_made(server: DashboardServer) -> None:
    acme = app_id(server, "Acme")
    move(server, f"/api/applications/{acme}/status", {"status": "screening"})
    # meanwhile the assistant moves it on
    server.api.tracker.applications.change_status(acme, Status.INTERVIEW)
    response = move(
        server, f"/api/applications/{acme}/undo", {"from": "applied", "to": "screening"}
    )
    assert response.status == 409
    assert "nothing was undone" in json.loads(body(response))["error"]
    assert status_of(server, "Acme") == "interview"
    bad = move(server, f"/api/applications/{acme}/undo", {"from": "applied", "to": "hired"})
    assert bad.status == 400


def test_a_move_against_the_rules_is_refused_with_the_reason(server: DashboardServer) -> None:
    globex = app_id(server, "Globex")
    response = move(server, f"/api/applications/{globex}/status", {"status": "applied"})
    assert response.status == 409
    assert "offer" in json.loads(body(response))["error"]
    assert status_of(server, "Globex") == "offer"


@pytest.mark.parametrize(
    ("data", "code"),
    [({"status": "hired"}, 400), ({}, 400), ([1, 2], 400), ({"status": "screening"}, 404)],
)
def test_bad_requests(server: DashboardServer, data: object, code: int) -> None:
    path = (
        "/api/applications/9999/status"
        if code == 404
        else (f"/api/applications/{app_id(server, 'Acme')}/status")
    )
    assert move(server, path, data).status == code
    assert status_of(server, "Acme") == "applied"


@pytest.mark.parametrize(
    ("origin", "key", "content_type"),
    [
        ("https://evil.example", "server's", "application/json"),  # another site
        (None, "server's", "application/json"),  # no Origin at all
        ("null", "server's", "application/json"),  # sandboxed frame or file
        ("same", None, "application/json"),  # no token: a cross-site form cannot set one
        ("same", "guessed", "application/json"),
        ("same", "server's", "text/plain"),  # what a cross-site form could send
        ("same", "server's", "application/x-www-form-urlencoded"),
    ],
)
def test_writes_only_come_from_the_dashboard_page(
    server: DashboardServer, origin: str | None, key: str | None, content_type: str
) -> None:
    acme = app_id(server, "Acme")
    response = move(
        server,
        f"/api/applications/{acme}/status",
        {"status": "rejected"},
        origin=origin,
        key=key,
        content_type=content_type,
    )
    assert response.status in (403, 415)
    assert status_of(server, "Acme") == "applied"


def test_refusals_reach_the_client_even_with_a_body(server: DashboardServer) -> None:
    # Unread request data makes Windows reset the connection before the answer is read.
    payload = json.dumps({"status": "rejected", "pad": "x" * 3000}).encode()
    for _ in range(20):
        response = request(
            server,
            "/api/applications/1/status",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            payload=payload,
        )
        assert response.status == 403
        assert request(server, "/", method="PUT", payload=payload).status == 405
        assert (
            request(server, "/", method="POST", host="evil.example", payload=payload).status == 403
        )


def test_an_oversized_body_is_refused_unread(server: DashboardServer) -> None:
    acme = app_id(server, "Acme")
    response = request(
        server,
        f"/api/applications/{acme}/status",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{server.port}",
            "X-Tracker-Token": server.guard.token or "",
        },
        payload=b" " * 5000,
    )
    assert response.status == 413


def test_read_only_mode_refuses_every_write(storage: Storage, clock: FakeClock) -> None:
    fill_demo(storage, now=clock.now)
    with DashboardServer(Tracker.create(storage, clock), port=0, read_only=True) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            data = json.loads(body(request(srv, "/api/dashboard")))
            assert data["read_only"] is True and data["token"] is None
            acme = app_id(srv, "Acme")
            response = move(srv, f"/api/applications/{acme}/status", {"status": "rejected"})
            assert response.status == 403
            assert status_of(srv, "Acme") == "applied"
        finally:
            srv.shutdown()
            thread.join(5)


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
