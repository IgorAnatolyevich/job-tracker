# How job-tracker works

The [README](../README.md) covers installing and using it. This page is the reference: every
tool, every rule, and how the code is built.

## Tools

| Tool | What it does |
| --- | --- |
| `add_application` | Add one application. Status defaults to `applied` if a date is given, else `wishlist`. |
| `add_applications` | Bulk add, for importing a pasted list (up to 500). Bad items and duplicates are skipped with a reason, the rest go through. |
| `update_status` | Move an application through its lifecycle, with an optional note. |
| `undo_status_change` | Take back the latest status change, made by mistake. |
| `add_note` | Attach a note. |
| `get_application` | One application with its notes, status history and interviews. |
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
| `export_csv` | Save applications and interviews as CSV files for Excel or Google Sheets. |

Analytics timings come from status changes recorded while tracking. Entries imported straight
into a later status count as replies but are left out of the timings, since their history does
not say when the reply came.

## Settings

| Environment variable | Default | Meaning |
| --- | --- | --- |
| `JOB_TRACKER_DB` | `~/.job-tracker/tracker.db` | Where the database lives (`~` is expanded). |
| `JOB_TRACKER_FOLLOW_UP_DAYS` | `7` | Days until an automatic follow-up; `0` turns them off. |

A new database and its folder are created readable by you only. Exports go to an `exports`
folder next to the database.

| Command-line option | Meaning |
| --- | --- |
| *(none)* | Run as an MCP server on stdio, for an AI app to start. |
| `--demo` | Use the fictional demo search in memory; your database is not opened. |
| `--web` | Open the dashboard in the browser instead of running the MCP server. |
| `--read-only` | Dashboard: show only, no moving applications. |
| `--port` | Dashboard port (default 8765, or a free one if it is taken). |
| `--no-browser` | Dashboard: print the address instead of opening the browser. |
| `--version` | Print the version and exit. |

## Rules the code enforces

- Statuses: `wishlist`, `applied`, `screening`, `interview`, `offer`, `rejected`, `ghosted`, `withdrawn`.
- Status only moves forward: `wishlist` → `applied` → `screening` → `interview` → `offer`, and
  any stage can skip ahead. `rejected`, `ghosted` and `withdrawn` take an application out of
  the process. An offer ends `rejected` (taken back) or `withdrawn` (declined).
- `rejected` and `withdrawn` are final. `ghosted` is not: companies do answer late, and a late
  reply moves it to screening or later.
- A finished application has no follow-up date: finishing clears it, and setting one is refused.
- A wrong change is undone with `undo_status_change`, which removes it from the history, rather
  than corrected by moving backwards. The history stays a true record for the analytics.
- Follow-ups plan themselves: sending an application, or moving it to screening, interview or
  offer, sets the follow-up a week later (counted from the application date when it is sent).
  A date you set yourself is never moved; finishing or ghosting clears any date.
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
- CSV exports are UTF-8 with a byte order mark, so Excel shows non-Latin text correctly; cells
  that a spreadsheet would run as a formula are defused.

## Design

Four layers, each depending only on the ones below it:

    interfaces (server/, web/, files.py) -> services/ -> storage/ -> domain/

`tests/test_architecture.py` checks this from the imports of every module, and fails on a
module nobody gave rules to, so a shortcut across layers fails the build. The rules live in
one place: the dashboard is told which statuses are columns, how quiet is too quiet and
where a card may move, and only draws. Times leave the services in the user's timezone;
limits and defaults are named once and quoted from there, also in the tool descriptions.

```
job_tracker/
  __main__.py        Startup, the composition root: reads the settings, wires storage,
                     services and the chosen interface.
  settings.py        JOB_TRACKER_DB, JOB_TRACKER_FOLLOW_UP_DAYS, default paths.
  demo/              The --demo search: fictional data in memory, dated relative to today.
    script.py          The search as data: applications and what happened to them.
    loader.py          Replaying it through the services, the clock moved to each event.
  server/            MCP, a thin layer: arguments in, JSON out.
    app.py             Builds the server and registers every tool.
    tools/             One class per service; each public method is a tool.
      base.py            What a set of tools is.
      applications.py    One application at a time: add, move, undo, notes, dates, search.
      imports.py         Importing a search under way.
      interviews.py      Scheduling meetings, recording them, what is coming up.
      reminders.py       Follow-ups, the day, ghosting.
      reports.py         Analytics and the CSV export.
    instructions.py    What the model is told, with statuses read from the domain.
    errors.py          Domain errors with hints ("undo it with undo_status_change").
    schema.py          JSON schema helpers for tool arguments.
  web/               The --web dashboard.
    server.py          HTTP transport: the page's files, requests, answers.
    security.py        Who may read and write: loopback, Host, Origin, token, CSP.
    api.py             The JSON API over the services, with no HTTP in it.
    errors.py          Domain errors as HTTP statuses.
    static/            The page; js/ holds one ES module per part (board, drag, charts...).
  files.py           Files written for the user, such as CSV exports.
  services/          Use cases: load what the rules need, ask the domain, run it in one
                     transaction, store the result, return it in local time. They check
                     the arguments of their own API, never a business rule.
    applications.py    Adding, the status lifecycle and undo, notes, follow-up dates.
    imports.py         A search under way: many applications at once, reply dates.
    interviews.py      Scheduling, recording outcomes, what is coming up.
    reminders.py       Follow-ups due, going quiet, mark_ghosted, the daily summary, the board.
    reports.py         Analytics and CSV export (text only; the interface saves the files).
    limits.py          Paging limits and defaults of the API, shared with the interfaces.
    tracker.py         The services wired together.
    context.py         What they share: the Service base, storage, clock, settings, local time.
    inputs.py          Describing invalid input, for the services and the interfaces.
  storage/           Persistence, no business rules: stores and finds what it is given.
    store.py           Storage: the database and its repositories, one per table.
    applications.py    Applications; a status change also writes the history.
    history.py         The status history.
    notes.py           Notes.
    interviews.py      Interviews.
    sql.py             Value conversions and WHERE clauses the repositories share.
    database.py        The connection and transactions.
    migrations.py      The schema as numbered migrations, frozen once shipped, and applying them.
  domain/            The rules, as plain data in, data out. No SQLite, files or MCP.
    statuses.py        Statuses, the groups the rules use, the order of the process,
                       the transition table.
    models.py          Pydantic models and the validation of new applications and meetings.
    limits.py          Limits of the data: text lengths, tags, meeting length.
    text.py            Comparable keys of names; checks of notes and short fields.
    applications.py    Defaults of a new application, what a move sets, follow-ups, undo.
    imports.py         When the reply date of an imported application may be filled in.
    reminders.py       Follow-up planning, quiet applications, how urgent the silence is.
    interviews.py      Which meetings may be added or completed, what one means for the
                       status and the follow-up.
    analytics.py       Response analytics over applications and status history.
    export.py          CSV text, with formula-like cells defused.
    urls.py            URL cleaning and job-board detection.
    errors.py          Expected failures: not found, not allowed, invalid input, duplicate.
```

The tests follow the same layers: `tests/domain`, `tests/storage`, `tests/services` and
`tests/interfaces`, with `tests/test_architecture.py` over all of them; test data and the
fake clock come from `tests/builders.py`. Every domain module has its own tests, so a rule
is checked where it lives, not only through a service.

The architecture tests also keep each kind of code in its layer: an import that reaches
upwards fails the build, and so does a service, repository or interface that raises a
business-rule error (`NotAllowedError` and its kind) instead of asking the domain.

The services depend on each other in one direction: `reminders` → `interviews` →
`applications` ← `imports`, and `reports` on none. `applications` owns an application's
status and follow-up date; the others change them only through it.

Decisions worth knowing:

- **Input is a model, validated once.** What an interface receives becomes a domain model
  (`NewApplication`, `NewInterview`, `InterviewChanges`) whose fields carry their limits; the
  layers below pass the model on instead of a list of loose arguments, and never re-check it.
- **Injectable clock.** The services take a `clock` function, so tests never depend on real time.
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

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mypy
```

The dashboard's files are checked in CI by ESLint (`eslint.config.js`) and Prettier
(`.prettierrc.json`), run with `npx` at the versions pinned in `.github/workflows/ci.yml`;
there are no packages to install. With Node.js, the same locally:

```bash
npx eslint@10.17.0 --max-warnings 0
npx prettier@3.10.3 --write "src/job_tracker/web/static/**/*.{js,css,html}"
```

Before calling a change done, go through [the checklist](CHECKLIST.md).

To run your working copy in Claude Desktop, point the config at it:

```json
"job-tracker": {
  "command": "uv",
  "args": ["--directory", "/path/to/job-tracker", "run", "job-tracker-mcp"]
}
```

On Windows, `uv run` reinstalls the project when dependencies change and fails while an MCP
client is running `job-tracker-mcp.exe`. Close the client or use `uv run --no-sync`.
