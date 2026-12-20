"""Limits and defaults of the service API, defined once.

The services enforce them; the interfaces use the same names for their defaults and quote
them in their descriptions, so a changed limit cannot leave a stale number behind.
"""

# list_applications / search
DEFAULT_SEARCH_LIMIT = 50
MAX_SEARCH_LIMIT = 500
# One import is one transaction holding the write lock; keep it short.
MAX_IMPORT_ITEMS = 500
# upcoming interviews
DEFAULT_UPCOMING_DAYS = 7
MAX_UPCOMING_DAYS = 366
# interviews
MAX_INTERVIEW_MINUTES = 24 * 60
MAX_INTERVIEW_FIELD_LENGTH = 500
