"""Start the MCP server on stdio: ``job-tracker-mcp`` or ``python -m job_tracker``.

The one place that reads the environment and wires storage, services and server together.
"""

import argparse
from collections.abc import Sequence

from .server import build_server
from .services import Tracker
from .settings import Settings
from .storage import Storage


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="job-tracker-mcp",
        description="Job application tracker, as an MCP server on stdio. Add it to an MCP "
        "client (Claude, ChatGPT desktop, Gemini CLI...) rather than running it by hand.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="serve a fictional job search kept in memory, to try the tool; your own "
        "database is not opened and nothing is kept after the server stops",
    )
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.demo:
        from .demo import DEMO_NOTICE, demo_tracker

        tracker = demo_tracker(follow_up_days=settings.follow_up_days)
        exports = settings.db_path.parent / "demo-exports"
        build_server(tracker, export_dir=exports, notice=DEMO_NOTICE).run("stdio")
        return
    tracker = Tracker.create(Storage(settings.db_path), follow_up_days=settings.follow_up_days)
    build_server(tracker, export_dir=settings.export_dir).run("stdio")


if __name__ == "__main__":
    main()
