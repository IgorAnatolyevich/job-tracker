"""Start the tracker: ``job-tracker-mcp`` (or ``python -m job_tracker``).

By default an MCP server on stdio, for an AI assistant; ``--web`` serves the dashboard
instead. The one place that reads the environment and wires everything together.
"""

import argparse
from collections.abc import Sequence

from .server import build_server
from .services import Tracker
from .settings import Settings
from .storage import Storage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="job-tracker-mcp",
        description="Job application tracker. Without options it runs as an MCP server on "
        "stdio: add it to an MCP client (Claude, ChatGPT desktop, Gemini CLI...) rather "
        "than running it by hand.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use a fictional job search kept in memory, to try the tool; your own "
        "database is not opened and nothing is kept after it stops",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="open the dashboard in the browser instead of running the MCP server",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="dashboard: show only, no moving applications between statuses",
    )
    parser.add_argument(
        "--port", type=int, default=None, help="dashboard port (default 8765, or a free one)"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="print the dashboard address, do not open it"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.web and (args.port is not None or args.no_browser or args.read_only):
        parser.error("--port, --no-browser and --read-only go with --web")
    settings = Settings.from_env()
    if args.demo:
        from .demo import demo_tracker

        tracker = demo_tracker(follow_up_days=settings.follow_up_days)
    else:
        tracker = Tracker.create(Storage(settings.db_path), follow_up_days=settings.follow_up_days)
    if args.web:
        from .web import serve
        from .web.app import DEFAULT_PORT

        port = DEFAULT_PORT if args.port is None else args.port
        serve(
            tracker,
            port=port,
            demo=args.demo,
            read_only=args.read_only,
            open_browser=not args.no_browser,
        )
    elif args.demo:
        from .demo import DEMO_NOTICE

        exports = settings.db_path.parent / "demo-exports"
        build_server(tracker, export_dir=exports, notice=DEMO_NOTICE).run("stdio")
    else:
        build_server(tracker, export_dir=settings.export_dir).run("stdio")


if __name__ == "__main__":
    main()
