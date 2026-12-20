"""A demo tracker: a fictional job search, dated relative to today.

``job-tracker-mcp --demo`` serves it from memory, so trying the tool (or taking screenshots)
never touches a real database, and every start begins fresh with up-to-date dates.

    script.py   the search as data: applications and what happened to them
    loader.py   replaying it through the services
"""

from .loader import demo_tracker, fill_demo

DEMO_NOTICE = (
    "This is a DEMO database with fictional companies, reset at every start. Mention that "
    "when it matters, and do not present the data as the user's own."
)

__all__ = ["DEMO_NOTICE", "demo_tracker", "fill_demo"]
