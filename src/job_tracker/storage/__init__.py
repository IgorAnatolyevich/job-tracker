"""Persistence: the SQLite database and files written for the user. No business rules here.

The repository stores and finds what it is given; deciding the values (keys, sources,
defaults, which change is allowed) is the services' job.
"""

from .database import SchemaTooNewError
from .migrations import SCHEMA_VERSION
from .repository import Storage

__all__ = ["SCHEMA_VERSION", "SchemaTooNewError", "Storage"]
