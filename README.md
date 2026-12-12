# alkham

[![PyPI](https://img.shields.io/pypi/v/alkham)](https://pypi.org/project/alkham/)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](https://pypi.org/project/alkham/)
[![CI](https://github.com/AliAA1444/alkham/actions/workflows/ci.yml/badge.svg)](https://github.com/AliAA1444/alkham/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

`alkham` saves your **Claude Code** and **Aider** sessions as readable Markdown
notes in your knowledge base (Obsidian or any Markdown folder). It also keeps a
record of the decisions made in those sessions, so the next session can pick up
from what was agreed.

It is a command-line tool and a Python library in one package. It runs locally:
no account, no telemetry, no network calls.

https://github.com/user-attachments/assets/dc24eeb9-c232-4280-81cf-7a093c612ecb

## The problem

A lot of real work happens in AI coding sessions: design choices, bug causes,
working commands, and the reasons behind them. That work is easy to lose:

- It sits in raw `.jsonl` or history files that nobody reads.
- Claude Code deletes old transcripts after 30 days by default.
- A new session starts with no memory of what was decided last time, so you
  explain it again, or the agent undoes an earlier decision.

## What it does

1. **Capture.** It reads the transcript your AI tool already wrote to disk and
   writes the conversation as one readable note per session.
2. **File.** It puts the note in the right project folder and links it from
   that project's Map of Content (MOC) page.
3. **Record decisions.** With the `/close` command, the agent ends the session
   with a short YAML block of decisions and open actions. `alkham` turns it into
   decision notes (`D-001`, …) and action notes (`A-001`, …), each with a status.
4. **Check approvals.** A decision is only marked `accepted` if the agent quotes
   your own words from that session and the quote is an actual approval. A
   question ("should we…?"), a suggestion or a "no" keeps it `proposed`. This
   works in English and Arabic.
5. **Resume.** `alkham resume` prints what a new session needs: accepted
   decisions, proposed ones, open actions, and the latest session notes. Run as
   a Claude Code SessionStart hook, it starts every new session with that
   context.

## Architecture

```mermaid
flowchart LR
    T["Transcript<br/>(Claude Code JSONL or Aider history)"] --> P["Parser registry<br/>get_parser_for()"]
    P --> S["Session object"]
    S --> R["Routing<br/>(project folder)"]
    R --> N["Session note (.md)"]
    N --> M["Project MOC"]
    S --> B["alkham-records block<br/>(from /close)"]
    B --> A["Approval check"]
    A --> D["Decision and action notes<br/>D-001, A-001"]
    D --> V["BRIEF.md and<br/>Obsidian Bases view"]
    D --> H["alkham resume<br/>(SessionStart hook)"]
    H --> C["Next Claude Code session"]
```

- Each tool has its own parser module behind one interface, so adding a tool
  only means adding a parser.
- Notes that `alkham` did not create are never rewritten.
- More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
  [docs/DECISION_MEMORY.md](docs/DECISION_MEMORY.md).

## Stack

- Python 3.9+
- [Typer](https://typer.tiangolo.com/) (CLI), Rich (terminal output), PyYAML,
  platformdirs
- watchdog (optional, for `alkham watch`)
- pytest, ruff, mypy; GitHub Actions; published to PyPI with Trusted Publishing

## How to run

```bash
pip install alkham            # or: pipx install alkham
alkham init                   # pick the output folder and options
alkham sync                   # capture the latest session
```

Optional background capture:

```bash
pip install 'alkham[watch]'
alkham watch
```

Decision memory for Claude Code:

```bash
alkham install-close-command  # adds /close, which asks the agent for the decision block
alkham install-hook           # runs `alkham resume --hook` at the start of each session
alkham install-skill          # adds the alkham-memory skill
```

Each installer keeps a dated `.bak-…` copy of any file it changes, and
`--print` shows what it would write without writing it.

Try it on a throwaway vault first:

```bash
bash examples/decision-memory/run_demo.sh
```

### Capture when you exit Claude Code

macOS / Linux (zsh or bash), add to `~/.zshrc` or `~/.bashrc`:

```bash
claude() { command claude "$@"; alkham sync; }
```

Windows (PowerShell):

```powershell
if (!(Test-Path -Path $PROFILE)) { New-Item -ItemType File -Path $PROFILE -Force }
Add-Content -Path $PROFILE -Value 'function claude { & claude.cmd $args; alkham sync }'
```

> **Security:** transcripts are saved as they are. `alkham` does not remove
> secrets, so don't capture sessions that contain live API keys or tokens.
> Path traversal and Markdown/YAML injection from transcript content are
> sanitized.

## Commands

| Command | What it does |
|---|---|
| `alkham init` | First-run setup (output folder, flavor, options) |
| `alkham sync [-t FILE] [-n]` | Capture the latest (or a given) session; `-n` is a dry run |
| `alkham watch` | Capture sessions automatically when they end |
| `alkham backfill [--since DATE] [--project NAME]` | Capture past sessions |
| `alkham config [--edit]` | Show or edit the config |
| `alkham moc --project NAME` | Rebuild a project's MOC page |
| `alkham brief [-p NAME] [--compact] [--write]` | Where a project stands: accepted, proposed, open |
| `alkham resume [-p NAME] [--hook]` | What a new session needs to pick a project up |
| `alkham recall WORDS [-p NAME] [-s STATUS]` | Search decisions and open items (English or Arabic) |
| `alkham records scan -p NAME` | Read decision blocks from notes already in the vault |
| `alkham install-close-command` / `install-hook` / `install-skill` | Set up Claude Code (see above) |

Every feature can be turned off in the config: project routing, MOC links,
tags, frontmatter, decision records, and the output flavor (`obsidian` or
`plain`).

## Use it as a library

```python
from alkham.parsers import get_parser_for

session = get_parser_for("chat_log.jsonl").parse()
session.messages        # list[Message]: user and assistant turns
session.files_modified  # files the agent changed
session.commands_run    # commands it ran
```

`get_parser_for` detects the source format and raises `UnknownSourceError` if
it doesn't recognize the file. The `Session` dataclass only gets additive
changes.

## Results

- Version 0.3.0 is on [PyPI](https://pypi.org/project/alkham/).
- 142 tests, plus ruff and mypy, pass in CI on Linux, macOS and Windows with
  Python 3.9 to 3.12.
- Supports two tools today: Claude Code and Aider.

## Roadmap

- Parsers for OpenAI Codex CLI and Cursor, once their on-disk formats are
  checked against real sessions.
- `/close` template: tell the agent that new items have no `id`, and make it
  work in folders that are not a project.
- Update the GitHub Actions versions that still run on Node.js 20.

## License

MIT © Ali Alkhamees
