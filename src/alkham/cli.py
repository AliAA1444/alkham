"""Typer CLI — the thin shell over the library (command definitions only).

Each command stays thin: load config, call the library, render via ``rich``.
``AlkhamError`` becomes a clean red message + nonzero exit. CLI options use the
default-first ``typer.Option`` style for reliable short-flag parsing on Py 3.9.
"""

from __future__ import annotations

from pathlib import Path
from typing import NoReturn, Optional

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
allowed-tools: Bash(alkham brief:*)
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
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_CLOSE_PROMPT, encoding="utf-8")
    console.print(f"[green]✓[/green] Installed /close -> {target}")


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
