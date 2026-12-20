"""The demo search as data: about five weeks of a fictional job search.

Days are counted back from "today", so the demo is always current. Company names are
fictional sample names; links use made-up ids or the reserved .example domain.
"""

from dataclasses import dataclass, field

from ..domain.models import InterviewKind, InterviewOutcome
from ..domain.statuses import Status


def _linkedin(n: int) -> str:
    return f"https://www.linkedin.com/jobs/view/{4000000100 + n}/"


def _greenhouse(slug: str, n: int) -> str:
    return f"https://job-boards.greenhouse.io/{slug}/jobs/{7000000 + n}"


def _workable(slug: str, n: int) -> str:
    return f"https://apply.workable.com/{slug}/j/DEMO{n:04d}/"


def _site(slug: str) -> str:
    return f"https://careers.{slug}.example/jobs/backend-engineer"


# -- what can happen to an application -----------------------------------------------------


@dataclass(frozen=True)
class ChangeStatus:
    """Move the application to a status, with an optional note."""

    status: Status
    note: str | None = None


@dataclass(frozen=True)
class AddNote:
    """Attach a note."""

    text: str


@dataclass(frozen=True)
class Schedule:
    """Book a meeting, named so that its outcome can be recorded later."""

    name: str  # to refer to the meeting when recording how it went
    kind: InterviewKind
    days_ago: int
    hour: int
    minutes: int
    with_whom: str | None
    location: str | None


@dataclass(frozen=True)
class Meeting:
    """A meeting of the story: when it was, who came, and how it went if it is over."""

    name: str
    kind: InterviewKind
    days_ago: int
    hour: int
    minutes: int = 60
    with_whom: str | None = None
    location: str | None = None
    outcome: InterviewOutcome | None = None
    notes: str | None = None


@dataclass(frozen=True)
class Record:
    """Record how a booked meeting went."""

    name: str
    outcome: InterviewOutcome
    notes: str | None


type Action = ChangeStatus | AddNote | Schedule | Record
# When it happens: (days ago, hour of the day, what).
type Event = tuple[int, int, Action]


@dataclass
class DemoApp:
    """One application of the demo search and what happened to it, in days before today."""

    key: str
    company: str
    role: str
    url: str | None
    applied: int | None  # days ago; None: still on the wishlist
    tags: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)


def _status(status: Status, note: str | None = None) -> ChangeStatus:
    return ChangeStatus(status, note)


def _note(text: str) -> AddNote:
    return AddNote(text)


def _interview(meeting: Meeting) -> list[Event]:
    """Schedule a meeting (two days ahead of it) and, if given, record how it went."""
    booking = Schedule(
        meeting.name,
        meeting.kind,
        meeting.days_ago,
        meeting.hour,
        meeting.minutes,
        meeting.with_whom,
        meeting.location,
    )
    events: list[Event] = [(meeting.days_ago + 2, 9, booking)]
    if meeting.outcome is not None:
        record = Record(meeting.name, meeting.outcome, meeting.notes)
        events.append((meeting.days_ago, meeting.hour + 2, record))
    return events


# -- the search ----------------------------------------------------------------------------


def script() -> list[DemoApp]:
    """The applications of the demo search, each with its events."""
    hr, tech, final = InterviewKind.HR, InterviewKind.TECHNICAL, InterviewKind.FINAL
    done = InterviewOutcome.COMPLETED
    return [
        # An offer after three rounds.
        DemoApp(
            "globex",
            "Globex",
            "Senior Backend Engineer",
            _site("globex"),
            33,
            ["fintech", "top-choice"],
            [
                (30, 11, _note("Recruiter wrote back, call booked")),
                *_interview(
                    Meeting(
                        "globex-hr",
                        hr,
                        27,
                        15,
                        minutes=30,
                        with_whom="Maria (recruiter)",
                        outcome=done,
                        notes="Salary range fits, remote two days a week",
                    )
                ),
                *_interview(
                    Meeting(
                        "globex-tech",
                        tech,
                        20,
                        14,
                        minutes=90,
                        with_whom="Anna, Tom (backend team)",
                        outcome=done,
                        notes="System design: payment ledger. Went well",
                    )
                ),
                *_interview(
                    Meeting(
                        "globex-final",
                        final,
                        11,
                        11,
                        with_whom="Head of Engineering",
                        outcome=done,
                        notes="Team fit, questions about on-call",
                    )
                ),
                (3, 16, _status(Status.OFFER, "Offer received, answer by Friday")),
            ],
        ),
        # Technical round tomorrow.
        DemoApp(
            "initech",
            "Initech",
            "Java Developer",
            _greenhouse("initech", 2),
            21,
            ["remote"],
            [
                (18, 10, _note("Recruiter replied the same week")),
                *_interview(
                    Meeting(
                        "initech-hr",
                        hr,
                        15,
                        16,
                        minutes=30,
                        with_whom="Peter (HR)",
                        outcome=done,
                        notes="Next: technical round with the team",
                    )
                ),
                *_interview(
                    Meeting(
                        "initech-tech",
                        tech,
                        -1,
                        15,
                        minutes=90,
                        with_whom="Anna, Tom (backend team)",
                        location="https://meet.example/initech-tech",
                    )
                ),
            ],
        ),
        # An HR call yesterday that still needs its outcome.
        DemoApp(
            "contoso",
            "Contoso",
            "Backend Engineer (Payments)",
            _site("contoso"),
            14,
            ["fintech"],
            [
                (9, 12, _status(Status.SCREENING, "Recruiter reached out on LinkedIn")),
                *_interview(Meeting("contoso-hr", hr, 1, 11, minutes=30, with_whom="Recruiter")),
            ],
        ),
        # Rejected after the technical round.
        DemoApp(
            "northwind",
            "Northwind Traders",
            "Senior Software Engineer",
            _workable("northwind", 4),
            19,
            [],
            [
                *_interview(
                    Meeting(
                        "northwind-tech",
                        tech,
                        9,
                        14,
                        with_whom="Two senior engineers",
                        outcome=done,
                        notes="Live coding plus Kafka questions",
                    )
                ),
                (2, 10, _status(Status.REJECTED, "Chose a candidate with more Kafka experience")),
            ],
        ),
        # A conversation under way, quiet for a few days.
        DemoApp(
            "woodgrove",
            "Woodgrove Bank",
            "Java Backend Developer",
            _linkedin(5),
            12,
            ["fintech"],
            [(5, 13, _status(Status.SCREENING, "Asked for a test assignment, waiting for it"))],
        ),
        # Rejected at the CV stage.
        DemoApp(
            "fabrikam",
            "Fabrikam",
            "Backend Developer",
            _linkedin(6),
            28,
            [],
            [(24, 9, _status(Status.REJECTED))],
        ),
        DemoApp(
            "litware",
            "Litware",
            "Senior Java Engineer",
            _greenhouse("litware", 7),
            25,
            [],
            [(20, 18, _status(Status.REJECTED))],
        ),
        DemoApp(
            "proseware",
            "Proseware",
            "Platform Engineer",
            _linkedin(8),
            22,
            ["remote"],
            [(19, 10, _status(Status.REJECTED))],
        ),
        DemoApp(
            "trey",
            "Trey Research",
            "Backend Engineer",
            _site("treyresearch"),
            16,
            [],
            [(13, 15, _status(Status.REJECTED))],
        ),
        DemoApp(
            "humongous",
            "Humongous Insurance",
            "Java Developer",
            _linkedin(10),
            11,
            [],
            [(9, 11, _status(Status.REJECTED))],
        ),
        # Gone silent, already marked ghosted.
        DemoApp(
            "southridge",
            "Southridge Video",
            "Backend Engineer",
            _linkedin(11),
            36,
            [],
            [(12, 10, _status(Status.GHOSTED, "Marked ghosted: no news for 24 days"))],
        ),
        DemoApp(
            "margies",
            "Margie's Travel",
            "Software Engineer",
            _site("margiestravel"),
            34,
            [],
            [(12, 10, _status(Status.GHOSTED, "Marked ghosted: no news for 22 days"))],
        ),
        # Sent, no news for two weeks or more: candidates for ghosting.
        DemoApp("tailspin", "Tailspin Toys", "Senior Backend Developer", _linkedin(13), 24, []),
        DemoApp(
            "relecloud",
            "Relecloud",
            "Cloud Backend Engineer",
            _greenhouse("relecloud", 14),
            20,
            ["remote"],
        ),
        DemoApp("alpine", "Alpine Ski House", "Java Developer", _linkedin(15), 17, []),
        DemoApp(
            "lucerne", "Lucerne Publishing", "Backend Engineer", _workable("lucerne", 16), 15, []
        ),
        # Recently sent: follow-ups come due a week after applying.
        DemoApp("fourthcoffee", "Fourth Coffee", "Backend Developer", _linkedin(17), 9, []),
        DemoApp(
            "adventure",
            "Adventure Works",
            "Senior Java Developer",
            _site("adventureworks"),
            8,
            ["top-choice"],
            [(8, 18, _note("Referred by a former colleague"))],
        ),
        DemoApp("tailwind", "Tailwind Traders", "Software Engineer (Java)", _linkedin(19), 7, []),
        DemoApp("vanarsdel", "VanArsdel", "Backend Engineer", _workable("vanarsdel", 20), 4, []),
        DemoApp("acme", "Acme", "Senior Backend Engineer", _linkedin(21), 2, ["remote"]),
        DemoApp("wingtip", "Wingtip Toys", "Java Engineer", _greenhouse("wingtip", 22), 1, []),
        # Still on the wishlist.
        DemoApp(
            "adatum", "A. Datum", "Staff Backend Engineer", _site("adatum"), None, ["top-choice"]
        ),
        DemoApp("wideworld", "Wide World Importers", "Backend Developer", _linkedin(24), None, []),
        DemoApp("coho", "Coho Vineyard", "Backend Engineer (check openings)", None, None, []),
    ]
