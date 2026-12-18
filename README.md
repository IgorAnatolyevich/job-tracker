# job-tracker

A local-first job application tracker that you drive in plain language.
It runs as an [MCP](https://modelcontextprotocol.io) server, so any MCP client can say
things like *"I applied to Acme as a Senior Java Developer today"* or
*"which applications need a follow-up this week?"*. Your data stays in a SQLite file on your machine.

> Status: early. The core (models, storage, rules, MCP tools) is done and tested.
> Posting checks and a read-only web view are on the roadmap below.

## Why

Spreadsheets and notes apps do not know what an application *is*: they cannot tell you that a
rejected application should not be reopened, that two links point to the same posting, or how
many of your applications ever got an answer. This project keeps those rules in code and
lets a language model do the typing.

## Quick start

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest          # run the tests
uv run job-tracker-mcp # start the server on stdio
```

Add it to an MCP client. For Claude Desktop, open *Settings → Developer → Edit Config* and add:

```json
{
  "mcpServers": {
    "job-tracker": {
      "command": "uv",
      "args": ["--directory", "C:\\path\\to\\job-tracker", "run", "job-tracker-mcp"]
    }
  }
}
```

The database lives in `~/.job-tracker/tracker.db`. Set `JOB_TRACKER_DB` to use another file
(`~` is expanded). A new database and its folder are created readable by you only.

## Tools

| Tool | What it does |
| --- | --- |
| `add_application` | Add one application. Status defaults to `applied` if a date is given, else `wishlist`. |
| `add_applications` | Bulk add, for importing a pasted list. Bad items and duplicates are skipped with a reason, the rest go through. |
| `update_status` | Move an application through its lifecycle, with an optional note. |
| `undo_status_change` | Take back the latest status change, made by mistake. |
| `add_note` | Attach a note. |
| `get_application` | One application with its notes and status history. |
| `list_applications` | Filter by status, company, tag, posting status. Newest first. |
| `set_follow_up` / `follow_ups_due` | Plan follow-ups and list what is due (overdue included). |
| `daily_summary` | What needs attention today: interviews today and tomorrow, interviews to record, follow-ups due, conversations under way, applications going quiet. |
| `schedule_interview` | Add an interview (HR, technical, take-home, final) with time, people and link. Moves the application forward. |
| `update_interview` | Reschedule, fix details, or record how it went (completed, cancelled, notes). |
| `upcoming_interviews` | Interviews from today through the next N days. |
| `mark_ghosted` | Lists applications with no news for `quiet_days`; called again with the chosen ids, marks them ghosted. |
| `set_reply_date` | Record when the company replied, for an application added already answered (e.g. imported). |
| `set_posting_status` | Mark the posting as open, closed or unknown (stamps the check date). |
| `response_analytics` | Counts per current status; reply, interview and offer rates by job board, tag and week or month sent; days to the first reply; days per stage; how long open applications have waited; at which stage rejections come; interviews held by kind. |

Analytics timings come from status changes recorded while tracking. Entries imported straight
into a later status count as replies but are left out of the timings, since their history does
not say when the reply came.

## Rules the code enforces

- Statuses: `wishlist`, `applied`, `screening`, `interview`, `offer`, `rejected`, `ghosted`, `withdrawn`.
- Status only moves forward: `wishlist` → `applied` → `screening` → `interview` → `offer`, and
  any stage can skip ahead. `rejected`, `ghosted` and `withdrawn` take an application out of
  the process. An offer ends `rejected` (taken back) or `withdrawn` (declined).
- `rejected` and `withdrawn` are final. `ghosted` is not: companies do answer late, and a late
  reply moves it to screening or later.
  A finished application has no follow-up date: finishing clears it, and setting one is refused.
- A wrong change is undone with `undo_status_change`, which removes it from the history, rather
  than corrected by moving backwards. The history stays a true record for the analytics.
- Follow-ups plan themselves: sending an application, or moving it to screening, interview or
  offer, sets the follow-up a week later (counted from the application date when it is sent).
  A date you set yourself is never moved; finishing or ghosting clears any date. Set
  `JOB_TRACKER_FOLLOW_UP_DAYS` to change the week, or to `0` to turn this off.
- Interviews prove progress: scheduling an HR call moves the application to `screening`, any
  other named round to `interview` (never backwards). After an interview the follow-up moves to
  a week after it, unless you set one yourself. An interview counts as completed only once it
  has started. Times without a timezone are your local time.
- "No news" counts from the last recorded status change, or from the application date if there
  was none since: an application imported a week after it was sent has been quiet for a week.
- A wishlist entry must be applied before it can be `rejected` or `ghosted`; withdrawing it
  means it was never sent.
- An application date means the application was sent. Leaving the wishlist (except by
  withdrawing) sets it to today, and so does adding an entry past the wishlist without a date.
- Company + role identify an application (case and spacing insensitive; the Cyrillic letters
  "yo" and "ye" count as one). The same posting URL under another name is a duplicate too.
  Duplicates are refused unless `allow_duplicate` is set.
- Job links are cleaned on the way in: tracking parameters are removed, LinkedIn links are reduced
  to the posting itself, identifying parameters such as Greenhouse's `gh_jid` are kept and put
  in a fixed order, so the same link with its parameters reordered is still a duplicate.
- The response rate is replies / sent applications. An application counts as answered if it
  *ever* reached screening, interview, offer or rejection, even if it later went quiet.
- Bulk import takes up to 500 entries per call. It skips invalid entries and duplicates with a
  reason; if anything unexpected fails, nothing from the batch is stored.

## Design

```
server.py     MCP tools, a thin layer. Expected errors become readable tool errors.
service.py    Commands and queries: checks each one against the rules, runs it in one
              transaction, stores the result. Takes a clock.
statuses.py   The lifecycle: statuses, the groups the rules use, the transition table.
reminders.py  Follow-up planning and quiet applications, as pure functions.
interviews.py What an interview means for the status and the follow-up, as pure functions.
analytics.py  Response analytics, as pure functions over applications and status history.
storage.py    SQLite with versioned migrations (PRAGMA user_version). No ORM.
models.py     Pydantic models and input validation.
urls.py       URL cleaning and job-board detection.
```

Decisions worth knowing:

- **Injectable clock.** The service takes a `clock` function, so tests never depend on real time.
- **UTC timestamps, local dates.** Instants are stored as UTC ISO strings (sortable as text);
  "today" for follow-ups comes from the machine's local timezone.
- **Status history is a table, not a column.** It is what makes the funnel numbers honest.
- **Plain `sqlite3`.** The schema is a handful of statements; an ORM would only hide it.
- **Check and write in one transaction.** Commands run in `BEGIN IMMEDIATE` transactions, so a
  rule checked at the start still holds at the write, whether the competing call comes from
  another thread (the MCP SDK runs sync tools on worker threads) or another process (two MCP
  clients on the same file). The database uses WAL so readers are not blocked by a writer.
- **Migrations are atomic.** Each migration and its `user_version` bump commit together. A
  database written by a newer version is refused instead of being misread.

## Development

```bash
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mypy
```

On Windows, `uv run` reinstalls the project when dependencies change and fails while an MCP
client is running `job-tracker-mcp.exe`. Close the client or use `uv run --no-sync`.

## Roadmap

- [ ] `check_postings`: adapters that detect closed postings (Greenhouse, Workable, Recruitee first;
      LinkedIn requires a login, so it stays manual)
- [x] Bulk import (`add_applications`)
- [ ] Date and status normalization for pasted lists (relative dates such as "2 weeks ago",
      status names in other languages)
- [ ] Read-only web view for phones
- [x] CI (GitHub Actions): tests, lint, formatting and types on Linux and Windows
- [x] Automatic follow-ups, daily summary, `mark_ghosted`
- [x] Interviews as events (date, type, people), "what's on this week"
- [ ] Keep the posting text and salary range when adding an application
