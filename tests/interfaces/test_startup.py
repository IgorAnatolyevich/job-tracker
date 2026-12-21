"""Starting the program: settings from the environment, stdio, demo and web modes."""

import subprocess
import sys
import tomllib
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import job_tracker
from job_tracker.settings import default_db_path, follow_up_days_from_env


async def _session_run(db: Path, env: dict[str, str]) -> tuple[str, list[str], dict[str, Any]]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "job_tracker"],
        env={"JOB_TRACKER_DB": str(db), **env},
    )
    with anyio.fail_after(60):
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            init = await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            result = await session.call_tool(
                "add_application",
                {"company": "Acme", "role": "Dev", "applied_on": date.today().isoformat()},
            )
            assert not result.is_error, result.content
            assert result.structured_content is not None
            return init.server_info.version, tools, result.structured_content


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


def test_database_path_can_be_overridden_by_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JOB_TRACKER_DB", str(tmp_path / "custom.db"))
    assert default_db_path() == tmp_path / "custom.db"
    monkeypatch.delenv("JOB_TRACKER_DB")
    assert default_db_path() == Path.home() / ".job-tracker" / "tracker.db"


def test_the_server_starts_over_stdio_and_reads_its_settings(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "tracker.db"
    version, tools, created = anyio.run(_session_run, db, {"JOB_TRACKER_FOLLOW_UP_DAYS": "3"})
    assert version == job_tracker.__version__
    assert {"add_application", "daily_summary", "undo_status_change"} <= set(tools)
    assert created["follow_up_on"] == (date.today() + timedelta(days=3)).isoformat()
    assert db.exists()


def test_demo_mode_serves_fictional_data_and_never_opens_the_real_database(
    tmp_path: Path,
) -> None:
    db = tmp_path / "real" / "tracker.db"
    companies, instructions = anyio.run(_demo_run, db)
    assert companies == ["Globex"]
    assert "DEMO" in instructions
    assert not db.exists() and not db.parent.exists()


def test_the_version_is_the_packages() -> None:
    with Path("pyproject.toml").open("rb") as file:
        assert job_tracker.__version__ == tomllib.load(file)["project"]["version"]
    result = subprocess.run(
        [sys.executable, "-m", "job_tracker", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert result.stdout.strip() == f"job-tracker-mcp {job_tracker.__version__}"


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
