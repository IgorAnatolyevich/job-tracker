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

The database lives in `~/.job-tracker/tracker.db`. Set `JOB_TRACKER_DB` to use another file.

## Tools

| Tool | What it does |
| --- | --- |
| `add_application` | Add one application. Status defaults to `applied` if a date is given, else `wishlist`. |
| `add_applications` | Bulk add, for importing a pasted list. Bad items are skipped with a reason, the rest go through. |
| `update_status` | Move an application through its lifecycle, with an optional note. |
| `add_note` | Attach a note. |
| `get_application` | One application with its notes and status history. |
| `list_applications` | Filter by status, company, tag, posting status. Newest first. |
| `set_follow_up` / `follow_ups_due` | Plan follow-ups and list what is due (overdue included). |
| `stale_applications` | Applied or screening with no change for N days. |
| `set_posting_status` | Mark the posting as open, closed or unknown (stamps the check date). |
| `funnel_stats` | Counts per status and how many applications got any reply. |

## Rules the code enforces

- Statuses: `wishlist`, `applied`, `screening`, `interview`, `offer`, `rejected`, `ghosted`, `withdrawn`.
- `rejected` and `withdrawn` are final. `ghosted` is not: companies do answer late.
- An application cannot go back to the wishlist. Leaving the wishlist sets the application date to today.
- Company + role identify an application (case, spacing and Cyrillic aware). Adding it twice is
  refused unless `allow_duplicate` is set.
- Job links are cleaned on the way in: tracking parameters are removed, LinkedIn links are reduced
  to the posting itself, identifying parameters such as Greenhouse's `gh_jid` are kept.
- The response rate counts an application as answered if it *ever* reached screening, interview,
  offer or rejection, even if it later went quiet.

## Design

```
server.py   MCP tools, a thin layer. Expected errors become readable tool errors.
service.py  Business rules (transitions, duplicates, follow-ups, funnel). Takes a clock.
storage.py  SQLite with versioned migrations (PRAGMA user_version). No ORM.
models.py   Pydantic models and input validation.
urls.py     URL cleaning and job-board detection.
```

Decisions worth knowing:

- **Injectable clock.** The service takes a `clock` function, so tests never depend on real time.
- **UTC timestamps, local dates.** Instants are stored as UTC ISO strings (sortable as text);
  "today" for follow-ups comes from the machine's local timezone.
- **Status history is a table, not a column.** It is what makes the funnel numbers honest.
- **Plain `sqlite3`.** The schema is five statements; an ORM would only hide it. Access is
  serialized with a lock because the MCP SDK runs sync tools on worker threads.

## Development

```bash
uv run pytest
uv run ruff check .
uv run ruff format .
```

## Roadmap

- [ ] `check_postings`: adapters that detect closed postings (Greenhouse, Workable, Recruitee first;
      LinkedIn requires a login, so it stays manual)
- [ ] Import from a pasted list with date and status normalization
- [ ] Read-only web view for phones
- [ ] CI (GitHub Actions)
