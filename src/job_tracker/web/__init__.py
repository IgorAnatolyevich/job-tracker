"""A dashboard in the browser: ``job-tracker-mcp --web``.

    server.py    HTTP transport: files, requests, answers
    security.py  who may read and write (loopback, Host, Origin, token, CSP)
    api.py       the JSON API over the services, with no HTTP in it
    errors.py    errors as HTTP statuses
    static/      the page: index.html, style.css and the script modules in js/
"""

from .server import DEFAULT_PORT, DashboardServer, serve

__all__ = ["DEFAULT_PORT", "DashboardServer", "serve"]
