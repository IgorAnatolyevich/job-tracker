"""Building the MCP server: the tools of every service, registered with error handling."""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from ..services import Tracker
from ..services.limits import MAX_IMPORT_ITEMS, MAX_SEARCH_LIMIT
from .errors import tool_errors
from .instructions import PROCESS_TEXT, with_notice
from .tools import (
    ApplicationTools,
    ImportTools,
    InterviewTools,
    ReminderTools,
    ReportTools,
    ToolSet,
)

SERVER_NAME = "job-tracker"

# Values quoted in tool descriptions as {name} placeholders, from where they are defined.
DESCRIPTION_VALUES = {
    "max_import_items": MAX_IMPORT_ITEMS,
    "max_search_limit": MAX_SEARCH_LIMIT,
    "process": PROCESS_TEXT,
}


def build_server(
    tracker: Tracker, *, export_dir: Path, version: str = "", notice: str | None = None
) -> MCPServer:
    """``version`` is reported to clients; ``notice`` is a line added to the instructions,
    e.g. that the data is a demo."""
    server = MCPServer(SERVER_NAME, version=version, instructions=with_notice(notice))
    for tool in _tools(_tool_sets(tracker, export_dir)):
        server.tool()(tool)
    return server


def _tool_sets(tracker: Tracker, export_dir: Path) -> list[ToolSet]:
    return [
        ApplicationTools(tracker.applications),
        ImportTools(tracker.imports),
        InterviewTools(tracker.interviews),
        ReminderTools(tracker.reminders),
        ReportTools(tracker.reports, export_dir=export_dir),
    ]


def _tools(tool_sets: Iterable[ToolSet]) -> list[Callable[..., Any]]:
    """Every tool, with domain errors reported to the model and its description filled in."""
    tools = []
    for tool_set in tool_sets:
        for method in tool_set.tools():
            tool = tool_errors(method)
            tool.__doc__ = (method.__doc__ or "").format_map(DESCRIPTION_VALUES)
            tools.append(tool)
    return tools
