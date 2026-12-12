"""The project brief — one short page that says where a project stands.

Pure rendering from records. The same text serves two readers:

* **You, in Obsidian** — ``<project>-BRIEF.md`` sits next to the project's MOC
  and links to every decision note and the session it came from.
* **A new agent** — ``alkham brief`` prints it, so a Claude Code SessionStart
  hook, an ``AGENTS.md`` line or a copy-paste gives the agent the current state
  without loading the vault. Accepted and proposed decisions are in separate,
  labelled sections so the agent cannot mistake one for the other.
"""

from __future__ import annotations

from collections.abc import Sequence

from alkham.flavors import Flavor
from alkham.records import Record, effective, superseded_by

AGENT_RULES = (
    "Accepted decisions are settled: follow them. Proposed decisions are NOT "
    "approved: do not build on them without asking. When you record changes, "
    "use these ids (`supersedes: [D-002]`, or `id: A-001` with `status: done`)."
)


def _clean(text: str) -> str:
    return " ".join(text.replace("[[", "[\\[").split())


def _short(text: str, limit: int = 220) -> str:
    text = _clean(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _line(record: Record, flavor: Flavor, extra: str = "") -> str:
    parts = [f"- **{record.id}** {_clean(record.title)}"]
    if record.why:
        parts.append(f" — why: {_short(record.why)}")
    refs = [flavor.link(record.stem, "note")]
    if record.source:
        refs.append("from " + flavor.link(record.source, record.date or "session"))
    if record.supersedes:
        verb = "replaces" if record.status == "accepted" else "would replace"
        refs.append(f"{verb} " + ", ".join(record.supersedes))
    if extra:
        refs.append(extra)
    parts.append(" (" + " · ".join(refs) + ")")
    return "".join(parts)


def render_brief(
    records: Sequence[Record],
    project: str,
    flavor: Flavor,
    *,
    generated_on: str,
    history_limit: int = 10,
) -> str:
    """Markdown brief for ``project`` from its records."""
    current = effective(records)
    replaced = superseded_by(records)
    by_id = {r.id: r for r in current}

    def pick(kind: str, status: str) -> list[Record]:
        chosen = [r for r in current if r.kind == kind and r.status == status]
        return sorted(chosen, key=lambda r: (r.date, r.id))

    accepted = pick("decision", "accepted")
    proposed = pick("decision", "proposed")
    open_items = pick("action", "open")
    past = [
        r
        for r in current
        if (r.kind == "decision" and r.status in ("superseded", "rejected"))
        or (r.kind == "action" and r.status in ("done", "dropped"))
    ]
    past.sort(key=lambda r: (r.date, r.id), reverse=True)

    blocks = [
        f"# {project} — where things stand",
        f"> Built by alkham on {generated_on} from this project's decision "
        "notes. " + AGENT_RULES,
    ]

    def section(title: str, lines: list[str], empty: str) -> None:
        blocks.append(f"## {title}\n\n" + ("\n".join(lines) if lines else f"_{empty}_"))

    def lines_for(items: list[Record]) -> list[str]:
        result = []
        for record in items:
            extra = ""
            if record.approval == "unverified":
                extra = "asked to be accepted, your approval not confirmed"
            result.append(_line(record, flavor, extra))
        return result

    section("Accepted decisions", lines_for(accepted), "None recorded yet.")
    section("Proposed — not approved yet", lines_for(proposed), "Nothing waiting.")
    section("Open items", lines_for(open_items), "Nothing open.")

    if history_limit <= 0:
        return "\n\n".join(blocks).rstrip() + "\n"

    history = []
    for record in past[:history_limit]:
        if record.status == "superseded" and record.id in replaced:
            newer = by_id.get(replaced[record.id])
            label = f"superseded by {replaced[record.id]}"
            if newer is not None:
                label += f" ({_clean(newer.title)})"
        else:
            label = record.status
        history.append(
            f"- ~~{record.id}~~ {_clean(record.title)} → {label} "
            f"({flavor.link(record.stem, 'note')})"
        )
    if len(past) > history_limit:
        history.append(f"- …and {len(past) - history_limit} older.")
    section("Changed or closed", history, "Nothing yet.")

    return "\n\n".join(blocks).rstrip() + "\n"
