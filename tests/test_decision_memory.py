"""End to end: three synthetic sessions (Arabic + English) -> vault -> brief.

The demo project ``souq-app``:
1. Nov 2  — JSON files accepted (user said so in Arabic); importer task opened.
2. Nov 20 — SQLite+FTS5 accepted, replacing D-001; migration task opened.
3. Dec 5  — the agent labels Meilisearch "accepted" with a quote the user never
            wrote, so alkham keeps it proposed; the migration task is closed.
4. Dec 10 — the agent marks a Redis cache "accepted" by quoting the user's
            real words "لا تعتمد Redis الحين" (don't approve Redis now): it stays
            proposed. WebP images, which the user did approve, are accepted.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from alkham.cli import _CLOSE_PROMPT, app
from alkham.config import build_config, save_config
from alkham.ledger import load_records, scan_project
from alkham.records import FENCE_TAG, effective
from alkham.sync import capture

FIX = Path(__file__).parent / "fixtures" / "decisions"
SESSIONS = [
    "s1-json-storage",
    "s2-move-to-sqlite",
    "s3-meilisearch-idea",
    "s4-redis-question",
]
runner = CliRunner()


@pytest.fixture()
def vault(tmp_path: Path):
    base = tmp_path / "vault"
    project = base / "10-Projects" / "souq-app"
    project.mkdir(parents=True)
    # a note the user already had: must be read, never rewritten
    (project / "Payments.md").write_text(
        "---\ntype: decision\nstatus: accepted\ntitle: الدفع عبر صفحة مستضافة\n"
        "---\n# الدفع\n\n## Why\n\nلا نخزن البطاقات.\n",
        encoding="utf-8",
    )
    cfg = build_config(base, "obsidian", min_messages=1)
    for name in SESSIONS:
        capture(FIX / f"{name}.jsonl", cfg)
    return cfg, project


def _state(cfg) -> dict[str, str]:
    return {r.id: r.status for r in effective(load_records("souq-app", cfg))}


def test_ledger_after_three_sessions(vault) -> None:
    cfg, project = vault
    assert _state(cfg) == {
        "Payments": "accepted",
        "D-001": "superseded",
        "D-002": "accepted",
        "D-003": "proposed",
        "D-004": "proposed",
        "D-005": "accepted",
        "A-001": "open",
        "A-002": "done",
        "A-003": "open",
    }
    d1 = next((project / "decisions").glob("D-001-*.md")).read_text("utf-8")
    assert "Superseded by [[D-002" in d1
    assert "اعتمدها" in d1  # the user's own approving words are the evidence
    d3 = next((project / "decisions").glob("D-003-*.md")).read_text("utf-8")
    assert "approval: unverified" in d3 and "sounds good" not in d3
    d4 = next((project / "decisions").glob("D-004-*.md")).read_text("utf-8")
    assert "approval: unverified" in d4 and "Redis" in d4


def test_brief_separates_accepted_from_proposed(vault) -> None:
    cfg, project = vault
    brief = (project / "souq-app-BRIEF.md").read_text("utf-8")
    accepted, rest = brief.split("## Proposed — not approved yet")
    proposed, rest = rest.split("## Open items")
    assert "D-002" in accepted and "D-003" not in accepted
    assert "D-003" in proposed and "would replace D-002" in proposed
    assert "A-001" in rest.split("## Changed or closed")[0]
    assert "~~D-001~~" in rest and "~~A-002~~" in rest
    moc = (project / "souq-app-MOC.md").read_text("utf-8")
    assert "[[souq-app-BRIEF|Where things stand]]" in moc
    assert "الدفع" in (project / "Payments.md").read_text("utf-8")
    assert "generator" not in (project / "Payments.md").read_text("utf-8")


def test_recapture_and_scan_change_nothing(vault) -> None:
    cfg, project = vault
    before = {p: p.read_text("utf-8") for p in project.rglob("*.md")}
    for name in SESSIONS:
        capture(FIX / f"{name}.jsonl", cfg)
    scan_project("souq-app", cfg)
    after = {p: p.read_text("utf-8") for p in project.rglob("*.md")}
    assert before == after


def test_later_approval_supersedes(vault, tmp_path: Path) -> None:
    cfg, project = vault
    note = project / "sessions" / "2026-12-09_approve.md"
    note.write_text(
        "---\ntags: [alkham/session]\ndate: '2026-12-09'\n---\n# t\n\n---\n\n"
        "## 👤 You\n\nتمام، اعتمد Meilisearch\n\n## 🤖 Assistant\n\n"
        f"```{FENCE_TAG}\n- id: D-003\n  status: accepted\n"
        "  evidence: تمام اعتمد Meilisearch\n```\n",
        encoding="utf-8",
    )
    scan_project("souq-app", cfg)
    state = _state(cfg)
    assert state["D-003"] == "accepted" and state["D-002"] == "superseded"


def test_pasted_reply_from_another_agent_is_picked_up(vault) -> None:
    cfg, project = vault
    (project / "codex-notes.md").write_text(
        f"Codex said:\n\n```{FENCE_TAG}\n- kind: action\n"
        "  title: Add Arabic stemming to search\n```\n",
        encoding="utf-8",
    )
    update = scan_project("souq-app", cfg)
    assert any("A-004" in s for s in update.summaries)


def test_cli_brief_and_recall(vault, tmp_path: Path, monkeypatch) -> None:
    cfg, _ = vault
    cfg_path = tmp_path / "config.yaml"
    save_config(cfg, cfg_path)
    monkeypatch.setenv("ALKHAM_CONFIG", str(cfg_path))
    work = tmp_path / "code" / "souq-app"
    work.mkdir(parents=True)
    monkeypatch.chdir(work)  # brief finds the project from the folder name
    out = runner.invoke(app, ["brief", "--compact"])
    assert out.exit_code == 0, out.output
    assert "## Accepted decisions" in out.output
    assert "Changed or closed" not in out.output
    hit = runner.invoke(app, ["recall", "بحث نصي", "-p", "souq-app"])
    assert hit.exit_code == 0 and hit.output.startswith("D-002  [accepted]")
    none = runner.invoke(app, ["recall", "kubernetes"])
    assert none.exit_code == 1


def test_records_off_keeps_old_behaviour(tmp_path: Path) -> None:
    cfg = build_config(tmp_path, "obsidian", min_messages=1, artifact_extraction=False)
    capture(FIX / "s1-json-storage.jsonl", cfg)
    assert not list(tmp_path.rglob("decisions"))
    assert not list(tmp_path.rglob("*-BRIEF.md"))


def test_close_prompt_print_and_shape() -> None:
    out = runner.invoke(app, ["install-close-command", "--print"])
    assert out.exit_code == 0
    assert out.output == _CLOSE_PROMPT
    assert f"```{FENCE_TAG}" in _CLOSE_PROMPT and "evidence" in _CLOSE_PROMPT


def test_pasted_block_cannot_approve(vault) -> None:
    cfg, project = vault
    (project / "codex-reply.md").write_text(
        f"Codex said:\n\n```{FENCE_TAG}\n- kind: decision\n"
        "  title: Serve images from a CDN\n  status: accepted\n"
        "  evidence: Serve images from a CDN\n```\n",
        encoding="utf-8",
    )
    update = scan_project("souq-app", cfg)
    cdn = [r for r in load_records("souq-app", cfg) if "CDN" in r.title]
    assert [r.status for r in cdn] == ["proposed"]
    assert any("cannot approve" in w for w in update.warnings)


_WIKILINK = re.compile(r"\[\[([^\]|#]+)")


def test_every_link_in_the_vault_resolves(vault) -> None:
    """What you click in Obsidian lands on a real note (or the table view)."""
    cfg, project = vault
    base = Path(cfg.output.base_path)
    names = {p.stem for p in base.rglob("*.md")} | {p.name for p in base.rglob("*")}
    for note in base.rglob("*.md"):
        for target in _WIKILINK.findall(note.read_text("utf-8")):
            assert target in names, f"{note.name} links to missing {target}"


def test_obsidian_table_view_is_written_and_linked(vault) -> None:
    cfg, project = vault
    view = yaml.safe_load((project / "souq-app-decisions.base").read_text("utf-8"))
    assert 'file.inFolder("10-Projects/souq-app")' in view["filters"]["and"]
    assert [v["name"] for v in view["views"]][:3] == [
        "Accepted",
        "Proposed, not approved",
        "Open items",
    ]
    moc = (project / "souq-app-MOC.md").read_text("utf-8").splitlines()
    assert moc[2].startswith("- ⭐ [[souq-app-BRIEF")
    assert moc[3].startswith("- 🗂 [[souq-app-decisions.base")


def _cli_env(cfg, tmp_path: Path, monkeypatch) -> Path:
    cfg_path = tmp_path / "config.yaml"
    save_config(cfg, cfg_path)
    monkeypatch.setenv("ALKHAM_CONFIG", str(cfg_path))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def test_resume_gives_a_new_session_the_same_starting_point(
    vault, tmp_path: Path, monkeypatch
) -> None:
    cfg, _ = vault
    _cli_env(cfg, tmp_path, monkeypatch)
    work = tmp_path / "code" / "souq-app"
    work.mkdir(parents=True)
    monkeypatch.chdir(work)
    out = runner.invoke(app, ["resume"])
    assert out.exit_code == 0, out.output
    accepted, rest = out.output.split("## Proposed — not approved yet")
    assert "D-002" in accepted and "D-003" not in accepted
    assert "D-003" in rest.split("## Open items")[0]
    assert "## Newest session notes" in out.output
    assert "2026-12-05" in out.output.split("## Newest session notes")[1]
    # as a SessionStart hook outside any project: silent, and never fails
    elsewhere = tmp_path / "Downloads"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    quiet = runner.invoke(app, ["resume", "--hook"])
    assert quiet.exit_code == 0 and quiet.output == ""


def test_installers_keep_your_customisations(
    vault, tmp_path: Path, monkeypatch
) -> None:
    cfg, _ = vault
    home = _cli_env(cfg, tmp_path, monkeypatch)
    close = home / ".claude" / "commands" / "close.md"
    close.parent.mkdir(parents=True)
    close.write_text("my own /close\n", encoding="utf-8")
    assert runner.invoke(app, ["install-close-command"]).exit_code == 0
    assert close.read_text("utf-8") == _CLOSE_PROMPT
    backups = list(close.parent.glob("close.md.bak-*"))
    assert [b.read_text("utf-8") for b in backups] == ["my own /close\n"]

    assert runner.invoke(app, ["install-skill"]).exit_code == 0
    skill = home / ".claude" / "skills" / "alkham-memory" / "SKILL.md"
    head = yaml.safe_load(skill.read_text("utf-8").split("---")[1])
    assert head["name"] == "alkham-memory" and "decided" in head["description"]

    settings = home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"model": "opus", "hooks": {}}), "utf-8")
    assert runner.invoke(app, ["install-hook"]).exit_code == 0
    assert runner.invoke(app, ["install-hook"]).exit_code == 0  # idempotent
    data = json.loads(settings.read_text("utf-8"))
    assert data["model"] == "opus"
    commands = [h["command"] for g in data["hooks"]["SessionStart"] for h in g["hooks"]]
    assert commands == ["alkham resume --hook"]
