"""Persistence: the SQLite database. No business rules here.

The repositories, one per table, store and find what they are given; deciding the values
(keys, sources, defaults, which change is allowed) is the services' job.
"""

from .database import SchemaTooNewError
from .migrations import SCHEMA_VERSION
from .store import Storage

__all__ = ["SCHEMA_VERSION", "SchemaTooNewError", "Storage"]
