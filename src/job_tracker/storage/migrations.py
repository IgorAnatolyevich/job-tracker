"""The database schema, as numbered migrations. Never edit one that has shipped: add a new one.

Each migration is SQL, or a function for changes SQL cannot express. ``migrate`` applies the
missing ones in order and records the count in ``PRAGMA user_version``.
"""

import sqlite3
from collections.abc import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

Migration = str | Callable[[sqlite3.Connection], None]


class SchemaTooNewError(RuntimeError):
    """The database was written by a newer version of job-tracker."""


# -- migration 4: URL cleaning as it was when the migration shipped ---------------------------
# A frozen copy, not an import of domain.urls: a migration must do the same thing on every
# database it ever runs on, even after the live cleaning rules change.

_V4_TRACKING_PARAMS = frozenset(
    {
        "trackingid",
        "ebp",
        "openbottomsheet",
        "isjobsearch",
        "ebskey",
        "ebsns",
        "gh_src",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "refid",
        "trk",
    }
)


def _v4_clean_url(raw: str) -> str:
    raw = raw.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ValueError(raw) from None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    if scheme not in {"http", "https"} or not host:
        raise ValueError(raw)
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    path = parts.path.rstrip("/")
    linkedin = host == "linkedin.com" or host.endswith(".linkedin.com")
    if linkedin and path.startswith("/jobs/view/"):
        query = ""
    else:
        kept = sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in _V4_TRACKING_PARAMS and not k.lower().startswith("utm_")
        )
        query = urlencode(kept)
    return urlunsplit((scheme, netloc, path, query, ""))


def _reclean_urls(conn: sqlite3.Connection) -> None:
    """Store every URL in its canonical form of the time (query parameters sorted)."""
    rows = conn.execute("SELECT id, url FROM applications WHERE url IS NOT NULL").fetchall()
    for app_id, url in rows:
        try:
            cleaned = _v4_clean_url(url)
        except ValueError:
            continue  # stored before validation existed: leave it as it is
        if cleaned != url:
            conn.execute("UPDATE applications SET url = ? WHERE id = ?", (cleaned, app_id))


MIGRATIONS: tuple[Migration, ...] = (
    # 1: initial schema
    """
    CREATE TABLE applications (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        company        TEXT NOT NULL,
        role           TEXT NOT NULL,
        company_key    TEXT NOT NULL,
        role_key       TEXT NOT NULL,
        url            TEXT,
        source         TEXT,
        applied_on     TEXT,
        status         TEXT NOT NULL,
        posting_status TEXT NOT NULL DEFAULT 'unknown',
        last_checked   TEXT,
        follow_up_on   TEXT,
        tags           TEXT NOT NULL DEFAULT '[]',
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    );
    CREATE INDEX idx_applications_status ON applications(status);
    CREATE INDEX idx_applications_company_role ON applications(company_key, role_key);

    CREATE TABLE notes (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        created_at     TEXT NOT NULL,
        text           TEXT NOT NULL
    );

    CREATE TABLE status_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        changed_at     TEXT NOT NULL,
        from_status    TEXT,
        to_status      TEXT NOT NULL
    );
    CREATE INDEX idx_status_history_application ON status_history(application_id);
    """,
    # 2: applied_on means "was actually sent"; URL lookup; 'ё' folds to 'е' in keys and tags
    """
    CREATE INDEX idx_applications_url ON applications(url);

    UPDATE applications
       SET company_key = replace(company_key, 'ё', 'е'),
           role_key    = replace(role_key, 'ё', 'е'),
           tags        = replace(tags, 'ё', 'е');

    -- wishlist entries that were withdrawn were never sent
    UPDATE applications SET applied_on = NULL
     WHERE status = 'withdrawn'
       AND EXISTS (SELECT 1 FROM status_history h
                    WHERE h.application_id = applications.id
                      AND h.from_status = 'wishlist' AND h.to_status = 'withdrawn');

    -- entries created past the wishlist without a date were sent when they were recorded
    UPDATE applications SET applied_on = substr(created_at, 1, 10)
     WHERE applied_on IS NULL AND status NOT IN ('wishlist', 'withdrawn');
    """,
    # 3: remember whether the follow-up date was planned automatically (existing ones were not)
    """
    ALTER TABLE applications ADD COLUMN follow_up_auto INTEGER NOT NULL DEFAULT 0;
    """,
    # 4: URLs with query parameters in canonical (sorted) order
    _reclean_urls,
    # 5: interviews as events
    """
    CREATE TABLE interviews (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id   INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        scheduled_at     TEXT NOT NULL,
        duration_minutes INTEGER,
        kind             TEXT NOT NULL,
        with_whom        TEXT,
        location         TEXT,
        outcome          TEXT NOT NULL DEFAULT 'scheduled',
        notes            TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL
    );
    CREATE INDEX idx_interviews_application ON interviews(application_id);
    CREATE INDEX idx_interviews_scheduled_at ON interviews(scheduled_at);
    """,
)

SCHEMA_VERSION = len(MIGRATIONS)


def migrate(conn: sqlite3.Connection) -> None:
    """Apply the migrations the database is missing, each in its own transaction.

    Safe against another process migrating the same file at the same time.
    """
    latest = len(MIGRATIONS)
    current = _user_version(conn)
    if current > latest:
        raise SchemaTooNewError(
            f"database schema version {current} is newer than this program supports "
            f"({latest}); upgrade job-tracker"
        )
    for version in range(current + 1, latest + 1):
        _apply(conn, version, MIGRATIONS[version - 1])


def _user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _apply(conn: sqlite3.Connection, version: int, migration: Migration) -> None:
    """Run one migration; the change and the version bump commit together or not at all."""
    try:
        if isinstance(migration, str):
            # executescript commits any open transaction, so the script carries its own
            # BEGIN and COMMIT.
            conn.executescript(
                f"BEGIN IMMEDIATE;\n{migration}\nPRAGMA user_version = {version};\nCOMMIT;"
            )
            return
        conn.execute("BEGIN IMMEDIATE")
        if _user_version(conn) >= version:
            conn.execute("ROLLBACK")
            return  # another process applied it while we waited
        migration(conn)
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute("COMMIT")
    except sqlite3.Error:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if _user_version(conn) < version:
            raise  # not applied by another process meanwhile: a real failure
