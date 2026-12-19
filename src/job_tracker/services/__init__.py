"""Use cases: check a command against the domain rules, run it in one transaction, store it.

    reminders ──> interviews ──> applications
    reports (reads only)

``applications`` owns an application's status and follow-up date; the others change them
only through it.
"""

from .context import Clock, local_now
from .tracker import Tracker

__all__ = ["Clock", "Tracker", "local_now"]
