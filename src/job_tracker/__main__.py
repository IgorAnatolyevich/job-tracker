"""Start the tracker: ``job-tracker-mcp`` (or ``python -m job_tracker``).

By default an MCP server on stdio, for an AI assistant; ``--web`` serves the dashboard
instead. The one place that reads the environment and wires everything together.
"""

import argparse
from collections.abc import Sequence

from . import __version__
from .demo import DEMO_NOTICE, demo_tracker
from .server import build_server
from .services import Tracker
from .settings import Settings
from .storage import Storage
from .web import DEFAULT_PORT, serve


def build_parser() -> argparse.ArgumentParser:
    """The command line: every option the program takes."""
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
        "--port",
        type=int,
        default=None,
        help=f"dashboard port (default {DEFAULT_PORT}, or a free one)",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="print the dashboard address, do not open it"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.web and (args.port is not None or args.no_browser or args.read_only):
        parser.error("--port, --no-browser and --read-only go with --web")
    settings = Settings.from_env()
    tracker = _tracker(settings, demo=args.demo)
    if args.web:
        _run_web(tracker, args)
    else:
        _run_mcp(tracker, settings, demo=args.demo)


def _tracker(settings: Settings, *, demo: bool) -> Tracker:
    """The user's tracker, or with --demo a fictional one in memory."""
    if demo:
        return demo_tracker(follow_up_days=settings.follow_up_days)
    return Tracker.create(Storage(settings.db_path), follow_up_days=settings.follow_up_days)


def _run_web(tracker: Tracker, args: argparse.Namespace) -> None:
    serve(
        tracker,
        port=DEFAULT_PORT if args.port is None else args.port,
        demo=args.demo,
        read_only=args.read_only,
        open_browser=not args.no_browser,
    )


def _run_mcp(tracker: Tracker, settings: Settings, *, demo: bool) -> None:
    if demo:
        server = build_server(
            tracker, export_dir=settings.demo_export_dir, version=__version__, notice=DEMO_NOTICE
        )
    else:
        server = build_server(tracker, export_dir=settings.export_dir, version=__version__)
    server.run("stdio")


if __name__ == "__main__":
    main()
