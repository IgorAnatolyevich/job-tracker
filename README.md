# job-tracker

[![CI](https://github.com/IgorAnatolyevich/job-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/IgorAnatolyevich/job-tracker/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/job-tracker-mcp)](https://pypi.org/project/job-tracker-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/job-tracker-mcp)](https://pypi.org/project/job-tracker-mcp/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/IgorAnatolyevich/job-tracker/blob/main/LICENSE)

**Track your job search by talking to your AI assistant: Claude, ChatGPT, Gemini, Copilot or any other app that supports MCP.**

Tell it what happened in plain words: *"applied to Acme as a backend developer today"*,
*"got an HR call from Globex on Tuesday at 3"*, *"Initech rejected me"*. It keeps the
record, reminds you when to follow up, shows what is on this week, and tells you where your
applications actually get answers.

No spreadsheet to maintain, no account to create: your data stays in one file on your
computer.

```
You:    I applied to Acme for the Senior Backend role today, here's the link:
        https://www.linkedin.com/jobs/view/4000000001/?trackingId=...
AI:     Added Acme / Senior Backend Developer (applied today). I'll remind you to
        follow up next Friday if they haven't answered.

You:    What should I do today?
AI:     One interview tomorrow: Globex, technical round at 15:00 with Anna.
        Follow-ups due: Initech (sent 8 days ago, no answer).
        Going quiet: 4 applications with no news for 2+ weeks. Mark them ghosted?

You:    How is my search going?
AI:     27 applications sent, 6 answered (22%). First answers come after 3 days
        (median). Company career pages answer twice as often as LinkedIn.
        All 5 rejections came before any call: worth revisiting the CV.
```

## What it does

- **Remembers every application**: company, role, link (tracking junk removed), status,
  notes, tags. Paste a whole list from your notes or a spreadsheet and it imports it.
- **Catches duplicates**: the same company and role, or the same posting under another name.
- **Plans follow-ups for you**: a week after you apply or after an interview, without
  touching dates you set yourself.
- **Keeps your interviews**: when, what kind, with whom, the call link, and how it went.
  *"What's on this week?"* just works.
- **Daily summary**: interviews today and tomorrow, follow-ups due, applications going quiet.
- **Honest analytics**: reply rate by job board, tag and week; days to the first answer; at
  which stage rejections come.
- **Exports to CSV** for Excel or Google Sheets, whenever you want.
- **Keeps the history honest**: statuses only move forward, and a mistake is undone rather
  than overwritten, so the numbers stay true.

## Why not just ask the assistant to remember?

You can, for a handful of applications. Past that, a chat's memory lets you down:

- **It is not a database.** Memory and chat history are notes the model rereads and
  rewrites. Entries get merged, summarized away or silently dropped, and nothing stops two
  copies of the same application.
- **Models are bad at counting.** "27 sent, 6 answered, 3 days to the first answer" has to be
  computed, not estimated. Here the numbers come from code over the full history.
- **Rules need code.** Statuses that only move forward, follow-ups that plan themselves,
  "no news for 14 days": a model may follow such rules most of the time; code follows them
  every time.
- **Your data is yours.** It sits in one file on your computer, not inside one provider's
  chat, and works with any assistant. Switch apps and nothing is lost; export it to a
  spreadsheet whenever you like.

The assistant does what it is good at: understanding "HR from Globex called, interview on
Tuesday at 3" and turning it into the right calls. The tracker keeps the record straight.

## Install

It is an [MCP](https://modelcontextprotocol.io) server: a small program that your AI app
starts on your computer. MCP is an open standard, so the same tracker works in Claude,
ChatGPT's desktop app, Gemini CLI, VS Code, Cursor and others; the steps below use Claude
Desktop, and [other apps](#other-apps) follow. Setup takes about five minutes.

**1. Install uv**, which downloads and runs the tracker (and Python, if you don't have it).

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS or Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**2. Add the tracker to Claude Desktop.** Open *Settings → Developer → Edit Config* and put
this into the file (merge it with what is there, if anything):

```json
{
  "mcpServers": {
    "job-tracker": {
      "command": "uvx",
      "args": ["job-tracker-mcp"]
    }
  }
}
```

**3. Restart Claude Desktop** completely (quit it, not just close the window). The first start
takes a minute while uv downloads what it needs. Then ask: *"what can the job tracker do?"*

Using **Claude Code** instead? One command:

```bash
claude mcp add --scope user job-tracker -- uvx job-tracker-mcp
```

### Try it without your data

Add a second entry that runs the demo: five weeks of a fictional search with an offer, an
interview tomorrow, follow-ups due and applications going quiet, all dated relative to today.
It lives in memory and resets at every start; your own database is never opened.

```json
"job-tracker-demo": { "command": "uvx", "args": ["job-tracker-mcp", "--demo"] }
```

Then ask *"what should I do today?"* or *"how is my search going?"*. In Claude Code:
`claude mcp add job-tracker-demo -- uvx job-tracker-mcp --demo`. Remove the entry when you
are ready to track your own search.

### See it on a dashboard

```
uvx job-tracker-mcp --web
```

opens a dashboard in your browser: key numbers, what to do today, the analytics as charts, and
a board by status where applications with no news turn amber after their follow-up is due (a
week by default) and red after two weeks.

Drag a card to another column to change its status: the same rules apply as when the
assistant does it, and a mistake is one click on *Undo*. Click a card for its full history.
The page refreshes on its own while you talk to the assistant. Add `--demo` to try it on the
fictional search, or `--read-only` to turn the moves off.

![The dashboard on the demo data](https://raw.githubusercontent.com/IgorAnatolyevich/job-tracker/main/docs/dashboard.png)

It listens on 127.0.0.1 only (port 8765, or `--port`) and refuses requests for any other host
name. A change is accepted only from the dashboard page itself (same origin, a per-run token,
JSON), so neither other computers nor other web pages can read or change your data.

### Other apps

Every app needs the same thing: the command `uvx` with the argument `job-tracker-mcp`.
Only where you put it differs.

| App | Where |
| --- | --- |
| **ChatGPT desktop app, Codex** | `~/.codex/config.toml` (they share it), or run `codex mcp add job-tracker -- uvx job-tracker-mcp`. See the TOML below. ChatGPT in the browser cannot start programs on your computer, so use the desktop app. |
| **Gemini CLI** | `~/.gemini/settings.json`: the same `mcpServers` block as for Claude Desktop. |
| **Cursor** | `~/.cursor/mcp.json`: the same `mcpServers` block. |
| **VS Code (Copilot agent mode)** | *MCP: Add Server* in the command palette, or `.vscode/mcp.json` with the block under `"servers"` instead of `"mcpServers"`. |
| **LM Studio** (local models, fully offline) | *Program → Edit mcp.json*: the same `mcpServers` block. |

For ChatGPT and Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.job-tracker]
command = "uvx"
args = ["job-tracker-mcp"]
```

How well the tracker is used depends on the model: it has to call the right tools at the
right time. Current models from the big providers do this well; small local models may miss.

### If it does not show up

- **"uvx not found"** or the tracker never appears: the app may not see the folder uv
  was installed to. Use the full path as `"command"`: run `where uvx` (Windows) or
  `which uvx` (macOS) in a terminal and paste the result, e.g.
  `"C:\\Users\\you\\.local\\bin\\uvx.exe"` or `"/Users/you/.local/bin/uvx"`.
- Still nothing in Claude Desktop: look at the log, `mcp-server-job-tracker.log`, in
  `%APPDATA%\Claude\logs` (Windows) or `~/Library/Logs/Claude` (macOS).

### Updating

uvx keeps the version it downloaded first. To get the newest one, run this in a terminal and
restart the app:

```bash
uv cache clean job-tracker-mcp
```

Your data is kept: the database is upgraded automatically. What changed in each version is on
the [releases page](https://github.com/IgorAnatolyevich/job-tracker/releases).

## Getting started

- **Import what you have.** Paste your list (from notes, a spreadsheet, anything) and say
  *"import these applications"*. The assistant turns it into entries and tells you what it skipped.
- **Tell it what happens**, as it happens: replies, rejections, interviews, offers.
- **Start the day with** *"what should I do today?"*
- **Once a week**: *"how is my search going?"* and *"which applications went quiet?"*

## Your data

- Everything is stored in one SQLite file: `~/.job-tracker/tracker.db` (on Windows,
  `C:\Users\<you>\.job-tracker\tracker.db`). Back it up by copying it.
- The tracker itself never goes online. Your AI assistant, of course, sees what you tell it
  and what the tracker answers, like anything else in your chat.
- `export_csv` saves everything as spreadsheets in `~/.job-tracker/exports/`.

## Under the hood

Python 3.13, the official MCP SDK, pydantic and plain SQLite; no other dependencies. The code
is split into four layers, and each may only use the ones below it:

```mermaid
flowchart LR
    I["Interfaces<br/>MCP tools, dashboard, CSV files"] --> S["Services<br/>use cases, one transaction each"]
    S --> R["Storage<br/>SQLite repositories, migrations"]
    S --> D["Domain<br/>rules and models, pure functions"]
    R --> D
    I -.->|models| D
```

Every business rule lives in the domain and is tested there, without a database. Tests and
linters enforce the layering, the size of functions and classes and the documentation, on
Linux and Windows in CI. The [reference](https://github.com/IgorAnatolyevich/job-tracker/blob/main/docs/HOW-IT-WORKS.md) covers every
tool, rule and setting, the design decisions and how to develop it; [the
checklist](https://github.com/IgorAnatolyevich/job-tracker/blob/main/docs/CHECKLIST.md) is what "done" means here.

Found a bug or missing something? [Open an issue](https://github.com/IgorAnatolyevich/job-tracker/issues).

## Ideas for later

- Keep the posting text and salary range with an application
- Relative dates ("2 weeks ago") and statuses in other languages when importing lists
- Check whether postings are still open (Greenhouse, Workable, Recruitee)
- A read-only view for your phone

## License

[MIT](https://github.com/IgorAnatolyevich/job-tracker/blob/main/LICENSE): free to use, change and share.
