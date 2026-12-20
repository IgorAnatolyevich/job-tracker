"""The server starts the way an MCP client starts it: a process speaking MCP over stdio."""

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def _session_run(db: Path, env: dict[str, str]) -> tuple[list[str], dict[str, Any]]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "job_tracker"],
        env={"JOB_TRACKER_DB": str(db), **env},
    )
    with anyio.fail_after(60):
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            result = await session.call_tool(
                "add_application",
                {"company": "Acme", "role": "Dev", "applied_on": date.today().isoformat()},
            )
            assert not result.is_error, result.content
            assert result.structured_content is not None
            return tools, result.structured_content


def test_the_server_starts_over_stdio_and_reads_its_settings(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "tracker.db"
    tools, created = anyio.run(_session_run, db, {"JOB_TRACKER_FOLLOW_UP_DAYS": "3"})
    assert {"add_application", "daily_summary", "undo_status_change"} <= set(tools)
    assert created["follow_up_on"] == (date.today() + timedelta(days=3)).isoformat()
    assert db.exists()


async def _demo_run(db: Path) -> tuple[list[str], str]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "job_tracker", "--demo"],
        env={"JOB_TRACKER_DB": str(db)},
    )
    with anyio.fail_after(60):
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            init = await session.initialize()
            result = await session.call_tool("list_applications", {"company": "Globex"})
            assert not result.is_error, result.content
            assert result.structured_content is not None
            found = result.structured_content["result"]
            return [app["company"] for app in found], init.instructions or ""


def test_demo_mode_serves_fictional_data_and_never_opens_the_real_database(
    tmp_path: Path,
) -> None:
    db = tmp_path / "real" / "tracker.db"
    companies, instructions = anyio.run(_demo_run, db)
    assert companies == ["Globex"]
    assert "DEMO" in instructions
    assert not db.exists() and not db.parent.exists()


def test_web_options_need_web() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "job_tracker", "--port", "9000"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 2
    assert "go with --web" in result.stderr
