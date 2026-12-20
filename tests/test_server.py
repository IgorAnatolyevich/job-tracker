"""End-to-end checks through the MCP tool layer, the way a client would call it."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from job_tracker.server import build_server
from job_tracker.services import Tracker
from job_tracker.settings import default_db_path, follow_up_days_from_env

EXPECTED_TOOLS = {
    "add_application",
    "add_applications",
    "update_status",
    "undo_status_change",
    "schedule_interview",
    "update_interview",
    "upcoming_interviews",
    "export_csv",
    "add_note",
    "get_application",
    "list_applications",
    "set_follow_up",
    "set_posting_status",
    "follow_ups_due",
    "response_analytics",
    "set_reply_date",
    "daily_summary",
    "mark_ghosted",
}


@pytest.fixture
def server(tracker: Tracker, tmp_path: Path) -> MCPServer:
    return build_server(tracker, export_dir=tmp_path / "exports")


def call(server: MCPServer, name: str, **arguments: Any) -> Any:
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error
    return result.structured_content


def test_all_tools_are_registered_with_descriptions(server: MCPServer) -> None:
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    assert all(t.description for t in tools)


def test_status_is_exposed_as_an_enum_in_the_schema(server: MCPServer) -> None:
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    schema = tools["update_status"].input_schema
    assert "rejected" in schema["$defs"]["Status"]["enum"]


def test_typical_session(server: MCPServer) -> None:
    app = call(
        server,
        "add_application",
        company="Northwind",
        role="Backend Developer",
        url="https://northwind.example/career/backend-developer?utm_source=chatgpt.com",
        applied_on="2026-12-12",
        tags=["Remote"],
    )
    assert app["status"] == "applied"
    assert app["url"] == "https://northwind.example/career/backend-developer"

    call(
        server, "update_status", application_id=app["id"], status="screening", note="HR call 13:00"
    )
    call(server, "set_follow_up", application_id=app["id"], follow_up_on="2026-12-18")

    due = call(server, "follow_ups_due")
    assert [a["company"] for a in due["result"]] == ["Northwind"]

    details = call(server, "get_application", application_id=app["id"])
    assert details["application"]["status"] == "screening"
    assert [n["text"] for n in details["notes"]] == ["HR call 13:00"]
    assert [h["to_status"] for h in details["history"]] == ["applied", "screening"]

    stats = call(server, "response_analytics")
    assert (stats["total"]["applied"], stats["total"]["responded"]) == (1, 1)
    assert stats["by_status"] == {"screening": 1}


def test_response_analytics_through_the_tool(server: MCPServer) -> None:
    call(
        server,
        "add_application",
        company="Acme",
        role="Dev",
        applied_on="2026-12-10",
        url="https://linkedin.com/jobs/view/1",
    )
    stats = call(server, "response_analytics", period="month", applied_from="2026-12-01")
    assert stats["total"]["applied"] == 1
    assert stats["by_source"][0]["key"] == "linkedin"
    assert stats["by_period"][0]["key"] == "2026-12-01"
    assert stats["awaiting_reply"]["max_days"] == 8


def test_set_reply_date_accepts_an_email_timestamp(server: MCPServer) -> None:
    app = call(
        server,
        "add_application",
        company="Globex",
        role="Dev",
        applied_on="2026-12-13",
        status="rejected",
    )
    result = call(
        server, "set_reply_date", application_id=app["id"], replied_at="2026-12-14T06:00:08Z"
    )
    assert [h["to_status"] for h in result["history"]] == ["applied", "rejected"]
    assert result["history"][1]["changed_at"] == "2026-12-14T08:00:08+02:00"
    stats = call(server, "response_analytics")
    assert stats["first_response_days"]["max_days"] == 1


def test_mark_ghosted_previews_before_changing_anything(server: MCPServer) -> None:
    app = call(server, "add_application", company="Quiet", role="Dev", applied_on="2026-12-01")
    preview = call(server, "mark_ghosted")
    assert preview["preview"] is True
    assert [c["application"]["id"] for c in preview["candidates"]] == [app["id"]]
    assert (
        call(server, "get_application", application_id=app["id"])["application"]["status"]
        == "applied"
    )

    result = call(server, "mark_ghosted", application_ids=[app["id"], 999])
    assert [a["status"] for a in result["marked"]] == ["ghosted"]
    assert [s["id"] for s in result["skipped"]] == [999]


def test_daily_summary_through_the_tool(server: MCPServer) -> None:
    call(server, "add_application", company="Old", role="Dev", applied_on="2026-12-01")
    summary = call(server, "daily_summary", quiet_days=10)
    assert summary["today"] == "2026-12-18"
    assert [a["company"] for a in summary["follow_ups_due"]] == ["Old"]
    assert summary["going_quiet"][0]["quiet_days"] == 17


@pytest.mark.parametrize(("raw", "expected"), [(None, 7), ("", 7), ("3", 3), ("0", None)])
def test_follow_up_days_from_environment(
    monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: int | None
) -> None:
    if raw is None:
        monkeypatch.delenv("JOB_TRACKER_FOLLOW_UP_DAYS", raising=False)
    else:
        monkeypatch.setenv("JOB_TRACKER_FOLLOW_UP_DAYS", raw)
    assert follow_up_days_from_env() == expected


@pytest.mark.parametrize("raw", ["soon", "-1"])
def test_bad_follow_up_days_stop_the_server(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("JOB_TRACKER_FOLLOW_UP_DAYS", raw)
    with pytest.raises(SystemExit, match="JOB_TRACKER_FOLLOW_UP_DAYS"):
        follow_up_days_from_env()


def test_list_applications_filters(server: MCPServer) -> None:
    call(server, "add_application", company="Acme", role="Dev", applied_on="2026-12-10")
    call(server, "add_application", company="Wish", role="Dev")
    found = call(server, "list_applications", status="wishlist")
    assert [a["company"] for a in found["result"]] == ["Wish"]


def test_bulk_import_reports_what_was_skipped_and_why(server: MCPServer) -> None:
    call(server, "add_application", company="Acme", role="Dev")
    result = call(
        server,
        "add_applications",
        items=[
            {"company": "Acme", "role": "dev"},  # duplicate
            {"company": "Initech", "role": "Senior Java Developer", "applied_on": "2026-12-10"},
            {"company": "No role here"},  # invalid
            {"company": "Bad", "role": "Link", "url": "ftp://nope"},  # invalid url
        ],
    )
    assert result["created_count"] == 1
    assert result["created"][0]["company"] == "Initech"
    reasons = {s["index"]: s["reason"] for s in result["skipped"]}
    assert set(reasons) == {0, 2, 3}
    assert "already tracked" in reasons[0]
    assert result["skipped"][0]["duplicate_of"] == 1
    assert "role" in reasons[2]
    assert "not a valid http" in reasons[3]


def test_bulk_import_parses_allow_duplicate_and_accepts_null_tags(server: MCPServer) -> None:
    call(server, "add_application", company="Acme", role="Dev")
    result = call(
        server,
        "add_applications",
        items=[
            {"company": "Acme", "role": "Dev", "allow_duplicate": "false"},
            {"company": "Other", "role": "Dev", "tags": None},
        ],
    )
    assert result["created_count"] == 1
    assert result["created"][0]["company"] == "Other"
    assert "already tracked" in result["skipped"][0]["reason"]


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("update_status", {"application_id": 99, "status": "rejected"}, "not found"),
        ("add_application", {"company": "", "role": "Dev"}, "company"),
        ("add_note", {"application_id": 99, "text": "hi"}, "not found"),
        ("list_applications", {"limit": 0}, "limit"),
        ("daily_summary", {"quiet_days": 0}, "quiet_days"),
    ],
)
def test_expected_failures_reach_the_client_with_a_readable_message(
    server: MCPServer, tool: str, arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(ToolError, match=message):
        asyncio.run(server.call_tool(tool, arguments))


def test_errors_carry_hints_about_this_servers_tools(server: MCPServer) -> None:
    app = call(server, "add_application", company="Acme", role="Dev", applied_on="2026-12-10")
    with pytest.raises(ToolError, match=r"already tracked \(id 1\)\. Pass allow_duplicate"):
        asyncio.run(server.call_tool("add_application", {"company": "acme", "role": "dev"}))
    call(server, "update_status", application_id=app["id"], status="interview")
    with pytest.raises(ToolError, match=r"only moves forward.*undo it with undo_status_change"):
        asyncio.run(
            server.call_tool("update_status", {"application_id": app["id"], "status": "screening"})
        )


def test_invalid_transition_message_is_readable(server: MCPServer) -> None:
    app = call(server, "add_application", company="Acme", role="Dev", applied_on="2026-12-10")
    call(server, "update_status", application_id=app["id"], status="rejected")
    with pytest.raises(ToolError, match="finished application"):
        asyncio.run(
            server.call_tool("update_status", {"application_id": app["id"], "status": "offer"})
        )


def test_database_path_can_be_overridden_by_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "custom.db"))
    assert default_db_path() == tmp_path / "custom.db"
    monkeypatch.delenv("JOB_TRACKER_DB")
    assert default_db_path() == Path.home() / ".job-tracker" / "tracker.db"


def test_bulk_import_advertises_the_item_fields(server: MCPServer) -> None:
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    item = tools["add_applications"].input_schema["properties"]["items"]["items"]
    assert {"company", "role", "url", "applied_on", "status", "allow_duplicate"} <= set(
        item["properties"]
    )
    assert set(item["required"]) == {"company", "role"}
    assert "$ref" not in str(item)  # self-contained: no dangling references
    assert "interview" in str(item["properties"]["status"])


def test_interviews_through_the_tools(server: MCPServer) -> None:
    app = call(server, "add_application", company="Acme", role="Dev", applied_on="2026-12-10")
    scheduled = call(
        server,
        "schedule_interview",
        application_id=app["id"],
        scheduled_at="2026-12-22T15:00",
        kind="technical",
        with_whom="Anna",
    )
    assert scheduled["interview"]["scheduled_at"] == "2026-12-22T15:00:00+02:00"
    assert scheduled["application"]["status"] == "interview"

    week = call(server, "upcoming_interviews")["result"]
    assert [(w["company"], w["interview"]["with_whom"]) for w in week] == [("Acme", "Anna")]

    interview_id = scheduled["interview"]["id"]
    updated = call(server, "update_interview", interview_id=interview_id, outcome="cancelled")
    assert updated["outcome"] == "cancelled"
    details = call(server, "get_application", application_id=app["id"])
    assert [i["outcome"] for i in details["interviews"]] == ["cancelled"]


def test_export_through_the_tool(server: MCPServer, tmp_path: Path) -> None:
    call(server, "add_application", company="Ёлка", role="Dev", applied_on="2026-12-10")
    files = call(server, "export_csv")["files"]
    assert [Path(f).name for f in files] == [
        "applications-2026-12-18.csv",
        "interviews-2026-12-18.csv",
    ]
    assert all(Path(f).parent == tmp_path / "exports" for f in files)


def test_tool_descriptions_quote_the_real_limits(server: MCPServer) -> None:
    from job_tracker.services.limits import MAX_IMPORT_ITEMS, MAX_SEARCH_LIMIT

    tools = {tool.name: tool.description or "" for tool in asyncio.run(server.list_tools())}
    assert f"at most {MAX_IMPORT_ITEMS}" in tools["add_applications"]
    assert f"(1-{MAX_SEARCH_LIMIT})" in tools["list_applications"]
    assert not [name for name, text in tools.items() if "{" in text]  # no placeholder left
