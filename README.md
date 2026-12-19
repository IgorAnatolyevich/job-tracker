# job-tracker

**Track your job search by talking to Claude.**

Tell it what happened in plain words: *"applied to Acme as a backend developer today"*,
*"got an HR call from Globex on Tuesday at 3"*, *"Initech rejected me"*. It keeps the
record, reminds you when to follow up, shows what is on this week, and tells you where your
applications actually get answers.

No spreadsheet to maintain, no account to create: your data stays in one file on your
computer.

```
You:    I applied to Acme for the Senior Backend role today, here's the link:
        https://www.linkedin.com/jobs/view/4000000001/?trackingId=...
Claude: Added Acme / Senior Backend Developer (applied today). I'll remind you to
        follow up next Friday if they haven't answered.

You:    What should I do today?
Claude: One interview tomorrow: Globex, technical round at 15:00 with Anna.
        Follow-ups due: Initech (sent 8 days ago, no answer).
        Going quiet: 4 applications with no news for 2+ weeks. Mark them ghosted?

You:    How is my search going?
Claude: 27 applications sent, 6 answered (22%). First answers come after 3 days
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

## Install

It is an [MCP](https://modelcontextprotocol.io) server: a small program that Claude Desktop
(or another MCP client) starts on your computer. Setup takes about five minutes.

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
      "args": [
        "--from",
        "https://github.com/IgorAnatolyevich/job-tracker/archive/refs/tags/v0.1.0.zip",
        "job-tracker-mcp"
      ]
    }
  }
}
```

**3. Restart Claude Desktop** completely (quit it, not just close the window). The first start
takes a minute while uv downloads what it needs. Then ask: *"what can the job tracker do?"*

Using **Claude Code** instead? One command:

```bash
claude mcp add --scope user job-tracker -- uvx --from https://github.com/IgorAnatolyevich/job-tracker/archive/refs/tags/v0.1.0.zip job-tracker-mcp
```

### If it does not show up

- **"uvx not found"** or the tracker never appears: Claude Desktop may not see the folder uv
  was installed to. Use the full path as `"command"`: run `where uvx` (Windows) or
  `which uvx` (macOS) in a terminal and paste the result, e.g.
  `"C:\\Users\\you\\.local\\bin\\uvx.exe"` or `"/Users/you/.local/bin/uvx"`.
- Still nothing: look at the log, `mcp-server-job-tracker.log`, in `%APPDATA%\Claude\logs`
  (Windows) or `~/Library/Logs/Claude` (macOS).

### Updating

Replace `v0.1.0` in the link with the newest version from the
[releases page](https://github.com/IgorAnatolyevich/job-tracker/releases) and restart Claude.
Your data is kept: the database is upgraded automatically.

## Getting started

- **Import what you have.** Paste your list (from notes, a spreadsheet, anything) and say
  *"import these applications"*. Claude turns it into entries and tells you what it skipped.
- **Tell it what happens**, as it happens: replies, rejections, interviews, offers.
- **Start the day with** *"what should I do today?"*
- **Once a week**: *"how is my search going?"* and *"which applications went quiet?"*

## Your data

- Everything is stored in one SQLite file: `~/.job-tracker/tracker.db` (on Windows,
  `C:\Users\<you>\.job-tracker\tracker.db`). Back it up by copying it.
- The tracker itself never goes online. Claude, of course, sees what you tell it and what
  the tracker answers, like anything else in your chat.
- `export_csv` saves everything as spreadsheets in `~/.job-tracker/exports/`.

## More

- [How it works](docs/HOW-IT-WORKS.md): every tool and rule, settings, the code's design,
  and how to develop it.
- Found a bug or missing something? [Open an issue](https://github.com/IgorAnatolyevich/job-tracker/issues).

### Ideas for later

- Keep the posting text and salary range with an application
- Relative dates ("2 weeks ago") and statuses in other languages when importing lists
- Check whether postings are still open (Greenhouse, Workable, Recruitee)
- A read-only view for your phone

## License

[MIT](LICENSE): free to use, change and share.
