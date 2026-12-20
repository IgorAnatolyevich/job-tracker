"""A demo tracker: about five weeks of a fictional job search, dated relative to today.

``job-tracker-mcp --demo`` serves it from memory, so trying the tool (or taking screenshots)
never touches a real database, and every start begins fresh with up-to-date dates.

The data is written through the services with the clock moved to each event, so the history,
the automatic follow-ups and the analytics come out exactly as if it had been tracked live.
Company names are fictional sample names; links use made-up ids or the reserved .example
domain.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import partial

from .domain.models import InterviewKind, InterviewOutcome, NewApplication
from .domain.reminders import DEFAULT_FOLLOW_UP_DAYS
from .domain.statuses import Status
from .services import Tracker, local_now
from .storage import Storage

DEMO_NOTICE = (
    "This is a DEMO database with fictional companies, reset at every start. Mention that "
    "when it matters, and do not present the data as the user's own."
)


def _linkedin(n: int) -> str:
    return f"https://www.linkedin.com/jobs/view/{4000000100 + n}/"


def _greenhouse(slug: str, n: int) -> str:
    return f"https://job-boards.greenhouse.io/{slug}/jobs/{7000000 + n}"


def _workable(slug: str, n: int) -> str:
    return f"https://apply.workable.com/{slug}/j/DEMO{n:04d}/"


def _site(slug: str) -> str:
    return f"https://careers.{slug}.example/jobs/backend-engineer"


@dataclass
class _App:
    key: str
    company: str
    role: str
    url: str | None
    applied: int | None  # days ago; None: still on the wishlist
    tags: list[str] = field(default_factory=list)
    # (days ago, hour, action); actions are run in time order across all applications
    events: list[tuple[int, int, "_Action"]] = field(default_factory=list)


_Action = Callable[["_Run", str], None]


def _status(status: Status, note: str | None = None) -> _Action:
    return lambda run, key: run.status(key, status, note)


def _note(text: str) -> _Action:
    return lambda run, key: run.note(key, text)


def _interview(
    name: str,
    kind: InterviewKind,
    days_ago: int,
    hour: int,
    *,
    minutes: int = 60,
    with_whom: str | None = None,
    location: str | None = None,
    outcome: InterviewOutcome | None = None,
    notes: str | None = None,
) -> list[tuple[int, int, _Action]]:
    """Schedule a meeting (two days ahead of it) and, if given, record how it went."""

    def schedule(run: "_Run", key: str) -> None:
        run.schedule(key, name, kind, run.at(days_ago, hour), minutes, with_whom, location)

    steps: list[tuple[int, int, _Action]] = [(days_ago + 2, 9, schedule)]
    if outcome is not None:
        done = outcome

        def record(run: "_Run", key: str) -> None:
            run.record(name, done, notes)

        steps.append((days_ago, hour + 2, record))
    return steps


def _script() -> list[_App]:
    hr, tech, final = InterviewKind.HR, InterviewKind.TECHNICAL, InterviewKind.FINAL
    done = InterviewOutcome.COMPLETED
    return [
        # An offer after three rounds.
        _App(
            "globex",
            "Globex",
            "Senior Backend Engineer",
            _site("globex"),
            33,
            ["fintech", "top-choice"],
            [
                (30, 11, _note("Recruiter wrote back, call booked")),
                *_interview(
                    "globex-hr",
                    hr,
                    27,
                    15,
                    minutes=30,
                    with_whom="Maria (recruiter)",
                    outcome=done,
                    notes="Salary range fits, remote two days a week",
                ),
                *_interview(
                    "globex-tech",
                    tech,
                    20,
                    14,
                    minutes=90,
                    with_whom="Anna, Tom (backend team)",
                    outcome=done,
                    notes="System design: payment ledger. Went well",
                ),
                *_interview(
                    "globex-final",
                    final,
                    11,
                    11,
                    with_whom="Head of Engineering",
                    outcome=done,
                    notes="Team fit, questions about on-call",
                ),
                (3, 16, _status(Status.OFFER, "Offer received, answer by Friday")),
            ],
        ),
        # Technical round tomorrow.
        _App(
            "initech",
            "Initech",
            "Java Developer",
            _greenhouse("initech", 2),
            21,
            ["remote"],
            [
                (18, 10, _note("Recruiter replied the same week")),
                *_interview(
                    "initech-hr",
                    hr,
                    15,
                    16,
                    minutes=30,
                    with_whom="Peter (HR)",
                    outcome=done,
                    notes="Next: technical round with the team",
                ),
                *_interview(
                    "initech-tech",
                    tech,
                    -1,
                    15,
                    minutes=90,
                    with_whom="Anna, Tom (backend team)",
                    location="https://meet.example/initech-tech",
                ),
            ],
        ),
        # An HR call yesterday that still needs its outcome.
        _App(
            "contoso",
            "Contoso",
            "Backend Engineer (Payments)",
            _site("contoso"),
            14,
            ["fintech"],
            [
                (9, 12, _status(Status.SCREENING, "Recruiter reached out on LinkedIn")),
                *_interview("contoso-hr", hr, 1, 11, minutes=30, with_whom="Recruiter"),
            ],
        ),
        # Rejected after the technical round.
        _App(
            "northwind",
            "Northwind Traders",
            "Senior Software Engineer",
            _workable("northwind", 4),
            19,
            [],
            [
                *_interview(
                    "northwind-tech",
                    tech,
                    9,
                    14,
                    with_whom="Two senior engineers",
                    outcome=done,
                    notes="Live coding plus Kafka questions",
                ),
                (2, 10, _status(Status.REJECTED, "Chose a candidate with more Kafka experience")),
            ],
        ),
        # A conversation under way, quiet for a few days.
        _App(
            "woodgrove",
            "Woodgrove Bank",
            "Java Backend Developer",
            _linkedin(5),
            12,
            ["fintech"],
            [(5, 13, _status(Status.SCREENING, "Asked for a test assignment, waiting for it"))],
        ),
        # Rejected at the CV stage.
        _App(
            "fabrikam",
            "Fabrikam",
            "Backend Developer",
            _linkedin(6),
            28,
            [],
            [(24, 9, _status(Status.REJECTED))],
        ),
        _App(
            "litware",
            "Litware",
            "Senior Java Engineer",
            _greenhouse("litware", 7),
            25,
            [],
            [(20, 18, _status(Status.REJECTED))],
        ),
        _App(
            "proseware",
            "Proseware",
            "Platform Engineer",
            _linkedin(8),
            22,
            ["remote"],
            [(19, 10, _status(Status.REJECTED))],
        ),
        _App(
            "trey",
            "Trey Research",
            "Backend Engineer",
            _site("treyresearch"),
            16,
            [],
            [(13, 15, _status(Status.REJECTED))],
        ),
        _App(
            "humongous",
            "Humongous Insurance",
            "Java Developer",
            _linkedin(10),
            11,
            [],
            [(9, 11, _status(Status.REJECTED))],
        ),
        # Gone silent, already marked ghosted.
        _App(
            "southridge",
            "Southridge Video",
            "Backend Engineer",
            _linkedin(11),
            36,
            [],
            [(12, 10, _status(Status.GHOSTED, "Marked ghosted: no news for 24 days"))],
        ),
        _App(
            "margies",
            "Margie's Travel",
            "Software Engineer",
            _site("margiestravel"),
            34,
            [],
            [(12, 10, _status(Status.GHOSTED, "Marked ghosted: no news for 22 days"))],
        ),
        # Sent, no news for two weeks or more: candidates for ghosting.
        _App("tailspin", "Tailspin Toys", "Senior Backend Developer", _linkedin(13), 24, []),
        _App(
            "relecloud",
            "Relecloud",
            "Cloud Backend Engineer",
            _greenhouse("relecloud", 14),
            20,
            ["remote"],
        ),
        _App("alpine", "Alpine Ski House", "Java Developer", _linkedin(15), 17, []),
        _App("lucerne", "Lucerne Publishing", "Backend Engineer", _workable("lucerne", 16), 15, []),
        # Recently sent: follow-ups come due a week after applying.
        _App("fourthcoffee", "Fourth Coffee", "Backend Developer", _linkedin(17), 9, []),
        _App(
            "adventure",
            "Adventure Works",
            "Senior Java Developer",
            _site("adventureworks"),
            8,
            ["top-choice"],
            [(8, 18, _note("Referred by a former colleague"))],
        ),
        _App("tailwind", "Tailwind Traders", "Software Engineer (Java)", _linkedin(19), 7, []),
        _App("vanarsdel", "VanArsdel", "Backend Engineer", _workable("vanarsdel", 20), 4, []),
        _App("acme", "Acme", "Senior Backend Engineer", _linkedin(21), 2, ["remote"]),
        _App("wingtip", "Wingtip Toys", "Java Engineer", _greenhouse("wingtip", 22), 1, []),
        # Still on the wishlist.
        _App("adatum", "A. Datum", "Staff Backend Engineer", _site("adatum"), None, ["top-choice"]),
        _App("wideworld", "Wide World Importers", "Backend Developer", _linkedin(24), None, []),
        _App("coho", "Coho Vineyard", "Backend Engineer (check openings)", None, None, []),
    ]


class _Run:
    """Moves the clock to each event and applies it."""

    def __init__(self, tracker: Tracker, clock: "_Clock", today: date) -> None:
        self.tracker = tracker
        self.clock = clock
        self.today = today
        self.ids: dict[str, int] = {}
        self.interviews: dict[str, int] = {}

    def at(self, days_ago: int, hour: int) -> datetime:
        day = self.today - timedelta(days=days_ago)
        return datetime.combine(day, time(hour % 24), tzinfo=self.clock.tz)

    def add(self, app: _App) -> None:
        applied_on = None if app.applied is None else self.today - timedelta(days=app.applied)
        new = NewApplication(
            company=app.company, role=app.role, url=app.url, applied_on=applied_on, tags=app.tags
        )
        self.ids[app.key] = self.tracker.applications.add(new).id

    def status(self, key: str, status: Status, note: str | None) -> None:
        self.tracker.applications.change_status(self.ids[key], status, note)

    def note(self, key: str, text: str) -> None:
        self.tracker.applications.add_note(self.ids[key], text)

    def schedule(
        self,
        key: str,
        name: str,
        kind: InterviewKind,
        when: datetime,
        minutes: int,
        with_whom: str | None,
        location: str | None,
    ) -> None:
        scheduled = self.tracker.interviews.schedule(
            self.ids[key],
            when,
            kind,
            duration_minutes=minutes,
            with_whom=with_whom,
            location=location,
        )
        self.interviews[name] = scheduled.interview.id

    def record(self, name: str, outcome: InterviewOutcome, notes: str | None) -> None:
        self.tracker.interviews.update(self.interviews[name], outcome=outcome, notes=notes)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.tz = now.tzinfo

    def __call__(self) -> datetime:
        return self.now


def fill_demo(storage: Storage, *, now: datetime | None = None) -> None:
    """Fill an empty storage with the demo search, dated so that ``now`` is "today"."""
    now = now or local_now()
    clock = _Clock(now)
    run = _Run(Tracker.create(storage, clock), clock, now.date())
    latest = now - timedelta(minutes=1)  # nothing in the history may come after "now"
    steps: list[tuple[datetime, int, Callable[[], None]]] = []
    for order, app in enumerate(_script()):
        added = run.at(40 if app.applied is None else app.applied, 9)
        steps.append((added, order, partial(run.add, app)))
        for days_ago, hour, action in app.events:
            steps.append((run.at(days_ago, hour), order, partial(action, run, app.key)))
    for when, _, step in sorted(steps, key=lambda s: (s[0], s[1])):
        clock.now = min(when, latest)
        step()
    clock.now = now


def demo_tracker(*, follow_up_days: int | None = DEFAULT_FOLLOW_UP_DAYS) -> Tracker:
    """A tracker over a fresh in-memory demo database, running on the real clock."""
    storage = Storage(":memory:")
    fill_demo(storage)
    return Tracker.create(storage, follow_up_days=follow_up_days)
