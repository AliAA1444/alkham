"""The impure edge for records: find a project's folder, read and write notes.

Layout (with routing on, the default)::

    <vault>/10-Projects/<project>/
        <project>-MOC.md          (existing)
        <project>-BRIEF.md        where things stand — written by alkham
        sessions/                 (existing session notes)
        decisions/D-001-....md    one note per decision / action

alkham reads every note in the project folder whose frontmatter says
``type: decision`` or ``type: action`` — including ones you wrote yourself —
but it only ever rewrites notes it generated (``generator: alkham``), and it
keeps anything you add below the end marker of those notes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from alkham.brief import render_brief
from alkham.config import Config
from alkham.flavors import get_flavor
from alkham.models import Session
from alkham.records import (
    ApplyResult,
    Record,
    apply_drafts,
    drafts_from_messages,
    extract_blocks,
    frontmatter,
    messages_from_note,
    record_from_note,
    render_record,
    superseded_by,
    tail_of,
    today,
)
from alkham.routing import (
    _within,
    decode_project,
    is_blocklisted,
    sanitize_segment,
)

DECISIONS_DIR = "decisions"
_SKIP_DIRS = {".obsidian", ".trash", ".git"}
_HEAD_BYTES = 8192


def records_enabled(config: Config) -> bool:
    """Records reuse the existing ``features.artifact_extraction`` toggle."""
    return config.features.artifact_extraction


def project_dir(project: str, config: Config) -> Path:
    """The folder a project's notes live in (routing on) or the vault root."""
    base = Path(config.output.base_path)
    seg = sanitize_segment(project)
    if config.features.routing and seg:
        return _within(base, base / config.output.projects_subdir / seg)
    return _within(base, base)


def project_for_cwd(cwd: str | None, config: Config) -> str:
    """The project name alkham's routing would give a session run in ``cwd``."""
    seg = sanitize_segment(decode_project(cwd))
    if not seg or is_blocklisted(seg, config.blocklist):
        return ""
    return seg


def _note_files(folder: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        files += [Path(root) / n for n in sorted(names) if n.endswith(".md")]
    return files


def _may_be_record(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            head = handle.read(_HEAD_BYTES)
    except OSError:
        return False
    return head.startswith("---") and (
        "type: decision" in head or "type: action" in head
    )


def load_records(project: str, config: Config) -> list[Record]:
    """Every decision/action note in the project's folder."""
    folder = project_dir(project, config)
    if not folder.is_dir():
        return []
    records: list[Record] = []
    for path in _note_files(folder):
        if not _may_be_record(path):
            continue
        record = record_from_note(path.read_text(encoding="utf-8"), path, project)
        if record is None:
            continue
        if config.features.routing or record.project == project:
            records.append(record)
    return records


@dataclass
class LedgerUpdate:
    project: str
    written: list[Path] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    brief: Path | None = None


def _write_if_changed(path: Path, text: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def commit(project: str, result: ApplyResult, config: Config) -> LedgerUpdate:
    """Write the changed records, re-mark superseded ones, refresh the brief."""
    update = LedgerUpdate(project=project, warnings=list(result.warnings))
    if not result.changes:
        return update
    folder = project_dir(project, config)
    flavor = get_flavor(config.output.flavor)

    existing = {r.id: r for r in load_records(project, config)}
    for change in result.changes:
        record = change.record
        if record.path is None:
            path = folder / DECISIONS_DIR / f"{record.stem}.md"
            record = replace(record, path=_within(folder, path))
        existing[record.id] = record
        update.summaries.append(f"{record.id} {change.summary}: {record.title}")

    ledger = list(existing.values())
    replaced = superseded_by(ledger)
    touched = {c.record.id for c in result.changes} | set(replaced)
    for record in ledger:
        if not record.generated or record.id not in touched or record.path is None:
            continue
        newer = existing.get(replaced.get(record.id, ""))
        old_text = (
            record.path.read_text(encoding="utf-8") if record.path.exists() else ""
        )
        text = render_record(record, flavor, replaced_by=newer, tail=tail_of(old_text))
        if _write_if_changed(record.path, text):
            update.written.append(record.path)

    update.brief = write_brief(project, config, records=load_records(project, config))
    return update


def write_brief(
    project: str, config: Config, *, records: list[Record] | None = None
) -> Path:
    """Write ``<project>-BRIEF.md`` and link it from the project MOC."""
    folder = project_dir(project, config)
    flavor = get_flavor(config.output.flavor)
    seg = sanitize_segment(project) or "inbox"
    if records is None:
        records = load_records(project, config)
    text = render_brief(records, project, flavor, generated_on=today())
    path = folder / f"{seg}-BRIEF.md"
    _write_if_changed(path, text)
    _link_from_moc(folder, seg, config)
    return path


def _link_from_moc(folder: Path, seg: str, config: Config) -> None:
    if not (config.features.auto_moc and config.output.flavor != "plain"):
        return
    moc = folder / f"{seg}-MOC.md"
    if not moc.exists():
        return
    text = moc.read_text(encoding="utf-8")
    stem = f"{seg}-BRIEF"
    if stem in text:
        return
    flavor = get_flavor(config.output.flavor)
    lines = text.splitlines()
    # put the brief right under the MOC heading so it is the first link
    insert_at = 1
    while insert_at < len(lines) and not lines[insert_at].strip():
        insert_at += 1
    lines.insert(insert_at, f"- ⭐ {flavor.link(stem, 'Where things stand')}")
    moc.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


# ── Entry points used by sync and the CLI ───────────────────────────────────


def record_session(
    session: Session, note_stem: str, config: Config
) -> LedgerUpdate | None:
    """Turn ``alkham-records`` blocks in a captured session into notes."""
    if not records_enabled(config):
        return None
    drafts, warnings = drafts_from_messages(session.messages)
    if not drafts and not warnings:
        return None
    project = (
        project_for_cwd(session.cwd, config)
        if config.features.routing
        else (sanitize_segment(session.project))
    )
    if not project:
        return LedgerUpdate(
            project="",
            warnings=[
                "records found but the session has no project folder "
                "(it went to the inbox); move the note and run "
                "`alkham records scan --project <name>`"
            ],
        )
    result = apply_drafts(
        load_records(project, config),
        drafts,
        project=project,
        source=note_stem,
        when=(session.started_at or today())[:10],
        human_texts=[m.content for m in session.messages if m.role == "human"],
    )
    result.warnings[:0] = warnings
    return commit(project, result, config)


def scan_project(project: str, config: Config) -> LedgerUpdate:
    """Read ``alkham-records`` blocks from notes already in the project folder.

    Session notes are checked like live sessions (approvals must quote your
    own messages). Any other note is treated as yours, so its statuses stand.
    """
    folder = project_dir(project, config)
    total = LedgerUpdate(project=project)
    if not folder.is_dir():
        total.warnings.append(f"no folder for {project!r} at {folder}")
        return total
    for path in _note_files(folder):
        if DECISIONS_DIR in path.relative_to(folder).parts[:1]:
            continue
        text = path.read_text(encoding="utf-8")
        if "alkham-records" not in text:
            continue
        messages = messages_from_note(text)
        if messages is not None:
            drafts, warnings = drafts_from_messages(messages)
            humans: list[str] | None = [
                m.content for m in messages if m.role == "human"
            ]
        else:
            drafts, warnings = extract_blocks(text)
            humans = None
        if not drafts and not warnings:
            continue
        when = str(frontmatter(text).get("date") or "")[:10] or today()
        result = apply_drafts(
            load_records(project, config),
            drafts,
            project=project,
            source=path.stem,
            when=when,
            human_texts=humans,
        )
        result.warnings[:0] = warnings
        update = commit(project, result, config)
        total.written += update.written
        total.summaries += update.summaries
        total.warnings += [f"{path.name}: {w}" for w in update.warnings]
    total.brief = write_brief(project, config)
    return total
