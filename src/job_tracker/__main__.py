"""Start the MCP server on stdio: ``job-tracker-mcp`` or ``python -m job_tracker``.

The one place that reads the environment and wires storage, services and server together.
"""

from .server import build_server
from .services import Tracker
from .settings import Settings
from .storage import Storage


def main() -> None:
    settings = Settings.from_env()
    tracker = Tracker.create(Storage(settings.db_path), follow_up_days=settings.follow_up_days)
    build_server(tracker, export_dir=settings.export_dir).run("stdio")


if __name__ == "__main__":
    main()
