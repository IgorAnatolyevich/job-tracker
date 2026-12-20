"""Use cases: check a command against the domain rules, run it in one transaction, store it.

    reminders ──> interviews ──> applications <── imports
    reports (reads only)

``applications`` owns an application's status and follow-up date; the others change them
only through it.
"""

from . import limits
from .context import Clock, local_now
from .inputs import format_validation_error
from .tracker import Tracker

__all__ = ["Clock", "Tracker", "format_validation_error", "limits", "local_now"]
