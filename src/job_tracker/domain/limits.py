"""Limits of the data itself: how long a text may be, how many tags, how long a meeting.

The limits of the API (page sizes, how far ahead to look) are the services' and live in
``services/limits.py``.
"""

MAX_NAME_LENGTH = 200  # company and role
MAX_URL_LENGTH = 2000
MAX_TAGS = 20
MAX_TAG_LENGTH = 40
MAX_NOTE_LENGTH = 5000  # notes, also an interview's notes
MAX_INTERVIEW_FIELD_LENGTH = 500  # with whom, where
MAX_INTERVIEW_MINUTES = 24 * 60
