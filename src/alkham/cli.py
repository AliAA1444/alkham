"""Typer CLI — the thin shell over the library (command definitions only).

Each command stays thin: load config, call the library, render via ``rich``.
``AlkhamError`` becomes a clean red message + nonzero exit. CLI options use the
default-first ``typer.Option`` style for reliable short-flag parsing on Py 3.9.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn, Optional

import typer
from rich.console import Console
from rich.markup import escape

from alkham import __version__
from alkham.backfill import backfill as run_backfill
from alkham.brief import render_brief
from alkham.config import Config, config_path, load_config, run_init_wizard
from alkham.errors import AlkhamError
from alkham.flavors import get_flavor
from alkham.formatter import render
from alkham.ledger import (
    LedgerUpdate,
    load_records,
    project_dir,
    project_for_cwd,
    recent_sessions,
    scan_project,
    write_brief,
)
from alkham.moc import rebuild_project_moc
from alkham.models import RenderedNote
from alkham.parsers import get_parser_for
from alkham.records import effective, today
from alkham.records import search as search_records
from alkham.sync import capture, latest_transcript, sync_latest
from alkham.watch import run_watch

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(
    name="alkham",
    help="Capture AI coding-CLI sessions as readable Markdown notes.",
    add_completion=False,
)

_CLOSE_PROMPT = """\
---
description: Record this session's decisions and open items for alkham
allowed-tools: Bash(alkham brief:*), Bash(alkham resume:*)
---
# /close — record decisions for alkham

alkham already saves the whole conversation, so do NOT summarise it. Reply
with ONE fenced block tagged `alkham-records` and nothing else. alkham turns it
into decision notes in Obsidian when it captures this session.

Current state of this project (use these ids):

!`alkham brief --compact`

Rules:
- `decision` = a choice about how the project works.
  - `accepted` ONLY if I approved it in this chat. Put my approving words,
    copied exactly, in `evidence`; without them alkham keeps it `proposed`.
    A question ("should we…?"), a suggestion, "maybe" or a "no" is not an
    approval, and alkham checks the sentence you quote.
  - `proposed` = suggested but not approved. `rejected` = I said no.
  - If an accepted decision replaces an older one, list the old id in
    `supersedes`.
- `action` = something still left to do (`open`).
- To change an earlier item, give its `id` and only what changed (for example
  `id: A-001` with `status: done`, or `id: D-003` with `status: accepted` and
  `evidence`).
- `why` is one or two sentences. Skip trivia. Nothing worth keeping: `[]`.

```alkham-records
- kind: decision
  title: <short title>
  status: proposed
  why: <reason>
  alternatives: [<option not chosen>]
  supersedes: []
  evidence: ""
- kind: action
  title: <what is left>
  status: open
```
"""


SKILL_NAME = "alkham-memory"

_SKILL = """\
---
name: alkham-memory
description: "Project decision memory kept by alkham in Obsidian. Use it when \
you start or resume work on a project, when the user asks what was decided, \
approved or left open and why, before changing something an earlier decision \
may cover, and when the session ends (/close)."
allowed-tools: Bash(alkham resume:*), Bash(alkham brief:*), Bash(alkham recall:*)
---
# alkham decision memory

alkham keeps, per project, one note per decision (D-001…) and per open item
(A-001…) in the user's Obsidian vault, plus a short brief. Read that, not the
whole vault.

1. **Start or resume:** run `alkham resume` in the project folder. It prints
   the accepted decisions, the proposals, the open items and the newest
   session notes. Use `alkham resume -p <project>` if you are elsewhere.
2. **Accepted** decisions are settled: follow them. **Proposed** ones are NOT
   approved: never build on them or describe them as decided; ask first.
   Superseded or rejected ones are history only.
3. **Looking something up:** `alkham recall "<words>"` (Arabic or English, or
   an id like `D-002`) shows the status, the reason and the source note. Only
   quote a decision as approved if recall says `[accepted]`.
4. **Ending:** the user runs `/close`; answer with the `alkham-records` block
   it asks for. Do not mark anything accepted unless the user approved it in
   this chat, and quote their approving words exactly.
"""


def _install_text(target: Path, text: str, what: str) -> None:
    """Write ``text`` to ``target``, keeping a dated copy of a changed file."""
    if target.exists():
        old = target.read_text(encoding="utf-8")
        if old == text:
            console.print(f"[green]✓[/green] {what} already up to date: {target}")
            return
        backup = target.with_name(
            f"{target.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        )
        shutil.copy2(target, backup)
        console.print(f"[yellow]![/yellow] Your previous {what} was kept at {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    console.print(f"[green]✓[/green] Installed {what} -> {target}")


HOOK_COMMAND = "alkham resume --hook"


def add_session_start_hook(settings: dict[str, Any]) -> bool:
    """Add alkham's SessionStart hook to Claude Code settings. False if present."""
    hooks = settings.setdefault("hooks", {})
    groups = hooks.setdefault("SessionStart", [])
    for group in groups:
        for hook in group.get("hooks", []) if isinstance(group, dict) else []:
            if "alkham resume" in str(hook.get("command", "")):
                return False
    groups.append({"hooks": [{"type": "command", "command": HOOK_COMMAND}]})
    return True


def _fail(error: Exception) -> NoReturn:
    err_console.print(f"[red]Error:[/red] {escape(str(error))}")
    raise typer.Exit(1)


def _report_records(update: LedgerUpdate) -> None:
    for line in update.summaries:
        console.print(f"[green]  ✓ Recorded:[/green] {escape(line)}", soft_wrap=True)
    for line in update.warnings:
        console.print(f"[yellow]  ! {escape(line)}[/yellow]", soft_wrap=True)


def _report(path: Path, note: RenderedNote | None) -> None:
    if note is None:
        console.print(f"Skipped {path.name}: below the message threshold.")
        return
    console.print(f"[green]✓ Captured:[/green] {note.filename} ({note.project})")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False, "--version", "-V", help="Show the alkham version and exit."
    ),
) -> None:
    """alkham — frictionless capture of AI coding sessions into Markdown."""
    if version:
        typer.echo(__version__)
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit()


@app.command()
def init() -> None:
    """Run the first-time setup wizard (pick output dir, flavor, toggles)."""
    run_init_wizard()


@app.command()
def sync(
    transcript: Optional[Path] = typer.Option(
        None, "--transcript", "-t", help="Capture a specific transcript."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", "-n", help="Render to stdout, write nothing."
    ),
) -> None:
    """Capture the most recent session (or a specific transcript)."""
    try:
        config = load_config()
        if dry_run:
            path = transcript or latest_transcript(config)
            if path is None:
                console.print("No transcripts found — check your config sources.")
                raise typer.Exit(1)
            markdown = render(get_parser_for(path).parse(), config).markdown
            console.print(markdown, markup=False)
            return
        if transcript is not None:
            _report(transcript, capture(transcript, config, _report_records))
            return
        result = sync_latest(config, _report_records)
        if result is None:
            console.print("No transcripts found — check your config sources.")
            raise typer.Exit(1)
        _report(*result)
    except AlkhamError as error:
        _fail(error)


@app.command()
def backfill(
    since: Optional[str] = typer.Option(
        None, "--since", help="Only sessions on/after YYYY-MM-DD."
    ),
    project: Optional[str] = typer.Option(None, "--project", help="Only this project."),
) -> None:
    """Batch-capture historical sessions across all sources."""
    try:
        config = load_config()
        notes = run_backfill(config, since=since, project=project)
    except AlkhamError as error:
        _fail(error)
    console.print(f"[green]✓[/green] Captured {len(notes)} session(s).")


@app.command(name="config")
def config_cmd(
    edit: bool = typer.Option(False, "--edit", help="Open the config in your editor."),
) -> None:
    """Print the config file path and contents (or open it)."""
    path = config_path()
    if edit:
        typer.launch(str(path))
        return
    if not path.exists():
        console.print(f"No config at {path}. Run `alkham init`.")
        raise typer.Exit(1)
    console.print(f"[bold]{path}[/bold]\n")
    console.print(path.read_text(encoding="utf-8"))


@app.command()
def moc(
    project: str = typer.Option(
        ..., "--project", help="Project to rebuild the MOC for."
    ),
) -> None:
    """Rebuild a project's Map of Content from its session notes."""
    try:
        config = load_config()
        count = rebuild_project_moc(project, config)
    except AlkhamError as error:
        _fail(error)
    console.print(f"Linked {count} note(s) into the {project} MOC.")


@app.command(name="install-close-command")
def install_close_command(
    print_only: bool = typer.Option(
        False, "--print", help="Print the command instead of installing it."
    ),
) -> None:
    """Install the /close decision-recording prompt into Claude Code."""
    if print_only:
        typer.echo(_CLOSE_PROMPT, nl=False)
        return
    target = Path.home() / ".claude" / "commands" / "close.md"
    _install_text(target, _CLOSE_PROMPT, "/close command")


@app.command(name="install-skill")
def install_skill(
    print_only: bool = typer.Option(
        False, "--print", help="Print the skill instead of installing it."
    ),
) -> None:
    """Install the alkham-memory skill so Claude Code reads decisions itself."""
    if print_only:
        typer.echo(_SKILL, nl=False)
        return
    target = Path.home() / ".claude" / "skills" / SKILL_NAME / "SKILL.md"
    _install_text(target, _SKILL, "alkham-memory skill")


@app.command(name="install-hook")
def install_hook(
    here: bool = typer.Option(
        False,
        "--here",
        help="Only this project (.claude/settings.local.json), not every project.",
    ),
    print_only: bool = typer.Option(
        False, "--print", help="Print the settings change instead of writing it."
    ),
) -> None:
    """Start every Claude Code session with `alkham resume` (SessionStart hook)."""
    if print_only:
        snippet: dict[str, Any] = {}
        add_session_start_hook(snippet)
        typer.echo(json.dumps(snippet, indent=2))
        return
    target = (
        Path.cwd() / ".claude" / "settings.local.json"
        if here
        else Path.home() / ".claude" / "settings.json"
    )
    try:
        settings = (
            json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
        )
    except json.JSONDecodeError as error:
        _fail(AlkhamError(f"{target} is not valid JSON ({error}); left unchanged."))
    if not isinstance(settings, dict):
        _fail(AlkhamError(f"{target} is not a JSON object; left unchanged."))
    if not add_session_start_hook(settings):
        console.print(f"[green]✓[/green] Hook already set in {target}")
        return
    _install_text(target, json.dumps(settings, indent=2) + "\n", "Claude Code settings")


@app.command()
def watch(
    quiet: Optional[float] = typer.Option(
        None, "--quiet", help="Seconds of inactivity before a file is captured."
    ),
) -> None:
    """Watch sources and auto-capture sessions as they go quiet (Ctrl-C to stop)."""
    try:
        config = load_config()
    except AlkhamError as error:
        _fail(error)
    console.print("[bold]alkham watch[/bold] — auto-capturing. Press Ctrl-C to stop.")

    def _printer(_path: Path, note: RenderedNote) -> None:
        console.print(f"[green]✓[/green] {note.filename} [dim]{note.project}[/dim]")

    try:
        run_watch(config, quiet_seconds=quiet, on_capture=_printer)
    except AlkhamError as error:
        _fail(error)
    console.print("Stopped.")


def _resolve_project(project: Optional[str], config: Config) -> str:
    name = project or project_for_cwd(str(Path.cwd()), config)
    if not name:
        raise AlkhamError(
            "No project: pass --project, or run this inside the project's folder."
        )
    return name


@app.command()
def brief(
    project: Optional[str] = typer.Option(
        None, "--project", "-p", help="Project name (default: current folder)."
    ),
    write: bool = typer.Option(
        False, "--write", help="Also refresh <project>-BRIEF.md in the vault."
    ),
    compact: bool = typer.Option(
        False, "--compact", help="Short form for agents: no history section."
    ),
) -> None:
    """Print where a project stands: accepted, proposed, open, changed.

    Built for a new agent session (Claude Code SessionStart hook, AGENTS.md,
    or copy-paste): it reads only the project's decision notes, never the
    whole vault.
    """
    try:
        config = load_config()
        name = _resolve_project(project, config)
        records = load_records(name, config)
        if write:
            write_brief(name, config, records=records)
    except AlkhamError as error:
        _fail(error)
    if not records:
        typer.echo(f"No alkham decision notes for {name} yet.")
        return
    text = render_brief(
        records,
        name,
        get_flavor(config.output.flavor),
        generated_on=today(),
        history_limit=0 if compact else 10,
    )
    typer.echo(text, nl=False)


@app.command()
def resume(
    project: Optional[str] = typer.Option(
        None, "--project", "-p", help="Project name (default: current folder)."
    ),
    hook: bool = typer.Option(
        False,
        "--hook",
        help="For a SessionStart hook: print nothing (and succeed) outside a "
        "known project.",
    ),
) -> None:
    """What a new session needs to pick a project up: settled, proposed, open,
    and the newest session notes. Reads only this project's notes."""
    try:
        config = load_config()
        name = _resolve_project(project, config)
        records = load_records(name, config)
        sessions = recent_sessions(name, config)
    except AlkhamError as error:
        if hook:
            raise typer.Exit(0) from None
        _fail(error)
    if not records and not sessions:
        if hook:
            raise typer.Exit(0)
        typer.echo(f"Nothing recorded for {name} yet.")
        return
    parts = []
    if records:
        parts.append(
            render_brief(
                records,
                name,
                get_flavor(config.output.flavor),
                generated_on=today(),
                history_limit=0,
            ).rstrip()
        )
    else:
        parts.append(f"# {name} — no decisions recorded yet")
    if sessions:
        folder = project_dir(name, config) / "sessions"
        parts.append(
            "## Newest session notes\n\n"
            + "\n".join(f"- {folder / (stem + '.md')}" for stem in sessions)
        )
    parts.append(
        "To look up a past decision and its reason: "
        '`alkham recall "<words>"`. At the end of the session the user runs '
        "`/close`."
    )
    typer.echo("\n\n".join(parts) + "\n", nl=False)


@app.command()
def recall(
    query: str = typer.Argument(..., help="Words to look for (Arabic or English)."),
    project: Optional[str] = typer.Option(
        None, "--project", "-p", help="Only this project (default: all)."
    ),
    status: Optional[str] = typer.Option(
        None, "--status", "-s", help="accepted | proposed | open | superseded …"
    ),
    limit: int = typer.Option(10, "--limit", "-n", help="Most results to show."),
) -> None:
    """Find decisions and open items by meaning words, id, or status."""
    try:
        config = load_config()
        if project:
            names = [project]
        else:
            root = Path(config.output.base_path) / config.output.projects_subdir
            names = (
                sorted(p.name for p in root.iterdir() if p.is_dir())
                if (config.features.routing and root.is_dir())
                else [""]
            )
        found = []
        for name in names:
            found += effective(load_records(name, config))
    except AlkhamError as error:
        _fail(error)
    hits = search_records(found, query, status=status)[:limit]
    if not hits:
        typer.echo("No matching decisions or items.")
        raise typer.Exit(1)
    base = Path(config.output.base_path)
    for record in hits:
        where = record.path.relative_to(base) if record.path else ""
        typer.echo(f"{record.id}  [{record.status}]  {record.project}  {record.title}")
        if record.why:
            typer.echo(f"    why: {' '.join(record.why.split())[:200]}")
        origin = f"  ·  from: {record.source}" if record.source else ""
        typer.echo(f"    note: {where}{origin}")


records_app = typer.Typer(help="Decision and action notes.", no_args_is_help=True)
app.add_typer(records_app, name="records")


@records_app.command("scan")
def records_scan(
    project: str = typer.Option(..., "--project", "-p", help="Project to scan."),
) -> None:
    """Pick up alkham-records blocks from notes already in the project folder."""
    try:
        config = load_config()
        if not project_dir(project, config).is_dir():
            raise AlkhamError(f"No folder for project {project!r} in the vault.")
        update = scan_project(project, config)
    except AlkhamError as error:
        _fail(error)
    _report_records(update)
    console.print(f"Brief: {update.brief}")
