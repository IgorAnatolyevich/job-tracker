"""A read-only dashboard in the browser: ``job-tracker-mcp --web``."""

from .app import DashboardServer, serve

__all__ = ["DashboardServer", "serve"]
