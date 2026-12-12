"""Decision/action records — extraction, approval check, supersede, render."""

from __future__ import annotations

from pathlib import Path

from alkham.flavors import get_flavor
from alkham.models import Message
from alkham.records import (
    APPROVES,
    NEGATED,
    NO_APPROVAL,
    NOT_FOUND,
    QUESTION,
    UNVERIFIED,
    VERIFIED,
    Record,
    apply_drafts,
    approval_verdict,
    drafts_from_messages,
    effective,
    extract_blocks,
    messages_from_note,
    normalize,
    quote_found,
    record_from_note,
    render_record,
    search,
    tail_of,
)

OBS = get_flavor("obsidian")


def _apply(existing, drafts, humans=("yes, go with sqlite",), source="s1"):
    return apply_drafts(
        existing,
        drafts,
        project="demo",
        source=source,
        when="2026-12-01",
        human_texts=list(humans) if humans is not None else None,
    )


def test_normalize_folds_arabic_variants_and_case() -> None:
    assert normalize("تمّ اعتماد SQLite!") == normalize("تم أعتماد sqlite")
    assert normalize("مكتبة") == normalize("مكتبه")
    assert normalize("على") == normalize("علي")


def test_extract_blocks_reads_list_and_single_mapping() -> None:
    text = (
        "before\n```alkham-records\n- kind: decision\n  title: A\n```\n"
        "```alkham-records\nkind: action\ntitle: B\n```"
    )
    items, warnings = extract_blocks(text)
    assert [i["title"] for i in items] == ["A", "B"]
    assert warnings == []


def test_extract_blocks_reports_bad_yaml() -> None:
    items, warnings = extract_blocks("```alkham-records\n- [unclosed\n```")
    assert items == [] and warnings


def test_only_assistant_blocks_are_drafts() -> None:
    block = "```alkham-records\n- kind: decision\n  title: X\n```"
    messages = [Message("human", block), Message("assistant", block)]
    items, _ = drafts_from_messages(messages)
    assert len(items) == 1


def test_quote_found_ignores_slash_commands_and_the_close_prompt() -> None:
    assert quote_found("اعتمدها", ["خلنا على JSON، اعتمدها"])
    assert not quote_found("close", ["/close"])
    assert not quote_found("go with x", ["```alkham-records\ngo with x\n```"])
    assert not quote_found("x", ["x y"])  # one-letter quotes never count


def test_accepted_needs_users_own_words() -> None:
    drafts = [
        {
            "kind": "decision",
            "title": "Use SQLite",
            "status": "accepted",
            "evidence": "go with SQLite",
        },
        {
            "kind": "decision",
            "title": "Add Redis",
            "status": "accepted",
            "evidence": "sounds great",
        },
    ]
    result = _apply([], drafts)
    by_title = {c.record.title: c.record for c in result.changes}
    assert by_title["Use SQLite"].status == "accepted"
    assert by_title["Use SQLite"].approval == VERIFIED
    assert by_title["Add Redis"].status == "proposed"
    assert by_title["Add Redis"].approval == UNVERIFIED
    assert by_title["Add Redis"].evidence == ""  # the made-up quote is not kept
    assert any("kept as proposed" in w for w in result.warnings)


def test_user_notes_are_trusted() -> None:
    result = _apply(
        [], [{"kind": "decision", "title": "T", "status": "accepted"}], humans=None
    )
    assert result.changes[0].record.status == "accepted"


def test_ids_are_sequential_per_kind() -> None:
    drafts = [
        {"kind": "decision", "title": "A"},
        {"kind": "action", "title": "B"},
        {"kind": "decision", "title": "C"},
    ]
    ids = [c.record.id for c in _apply([], drafts).changes]
    assert ids == ["D-001", "A-001", "D-002"]


def _rec(rid: str, status: str, supersedes=(), kind="decision") -> Record:
    return Record(
        id=rid,
        kind=kind,
        title=rid,
        status=status,
        project="demo",
        supersedes=list(supersedes),
        key=rid,
        history=[],
    )


def test_only_accepted_decisions_supersede() -> None:
    old = _rec("D-001", "accepted")
    proposal = _rec("D-002", "proposed", supersedes=["D-001"])
    assert {r.id: r.status for r in effective([old, proposal])}["D-001"] == "accepted"
    approved = _rec("D-002", "accepted", supersedes=["D-001"])
    assert {r.id: r.status for r in effective([old, approved])}["D-001"] == "superseded"


def test_update_by_id_and_replay_is_idempotent() -> None:
    first = _apply([], [{"kind": "action", "title": "Write importer"}]).changes[0]
    record = first.record
    done = _apply([record], [{"id": "A-1", "status": "done"}], source="s2")
    closed = done.changes[0].record
    assert closed.id == "A-001" and closed.status == "done"
    # re-capturing the first session must not reopen it
    replay = _apply([closed], [{"kind": "action", "title": "Write importer"}])
    assert replay.changes == []


def test_unknown_id_and_hand_notes_are_left_alone() -> None:
    hand = Record(
        id="D-001",
        kind="decision",
        title="Mine",
        status="accepted",
        project="demo",
        generated=False,
    )
    result = _apply(
        [hand],
        [{"id": "D-001", "status": "rejected"}, {"id": "D-009", "status": "rejected"}],
    )
    assert result.changes == []
    assert len(result.warnings) == 2


def test_render_roundtrip_keeps_fields_and_user_tail(tmp_path: Path) -> None:
    record = (
        _apply(
            [],
            [
                {
                    "kind": "decision",
                    "title": "Use [[SQLite]]",
                    "status": "accepted",
                    "why": "Fast enough.",
                    "alternatives": ["Postgres"],
                    "evidence": "go with SQLite",
                }
            ],
        )
        .changes[0]
        .record
    )
    text = render_record(record, OBS, tail="\nmy own notes\n")
    assert "[[SQLite]]" not in text  # untrusted links neutralized
    assert "go with SQLite" in text and "my own notes" in text
    path = tmp_path / "D-001-use-sqlite.md"
    loaded = record_from_note(text, path, "demo")
    assert loaded is not None
    assert loaded.status == "accepted" and loaded.why == "Fast enough."
    assert loaded.alternatives == ["Postgres"] and loaded.generated
    assert loaded.key == record.key
    assert "my own notes" in tail_of(text)


def test_superseded_note_links_its_replacement() -> None:
    old = _rec("D-001", "accepted")
    new = _rec("D-002", "accepted", supersedes=["D-001"])
    text = render_record(old, OBS, replaced_by=new)
    assert "status: superseded" in text and "Superseded by [[D-002" in text


def test_hand_written_note_is_read() -> None:
    text = "---\ntype: decision\nstatus: accepted\n---\n# الدفع المستضاف\n"
    record = record_from_note(text, Path("Payments.md"), "demo")
    assert record is not None
    assert record.title == "الدفع المستضاف" and not record.generated


def test_messages_from_session_note() -> None:
    note = (
        "---\ntags: [alkham/session]\n---\n# t\n\n---\n\n## 👤 You\n\nhello\n\n"
        "## 🤖 Assistant\n\nhi\n"
    )
    messages = messages_from_note(note)
    assert messages is not None
    assert [m.role for m in messages] == ["human", "assistant"]
    assert messages_from_note("# just a note\n") is None


def test_search_is_arabic_aware_and_prefers_current() -> None:
    a = Record(
        id="D-001",
        kind="decision",
        title="JSON files",
        status="superseded",
        project="p",
        why="",
    )
    b = Record(
        id="D-002",
        kind="decision",
        title="SQLite",
        status="accepted",
        project="p",
        why="ملفات JSON بطيئة وSQLite يعطي بحث نصي",
    )
    assert search([a, b], "json")[0].id == "D-002"
    assert search([a, b], "البحث النصي") == [b]
    assert search([a, b], "d-1") == [a]


def test_agent_cannot_undo_an_accepted_decision_without_your_words() -> None:
    settled = _rec("D-001", "accepted")
    result = _apply(
        [settled],
        [{"id": "D-001", "status": "rejected"}, {"id": "D-001", "status": "accepted"}],
    )
    assert result.changes == []
    assert any("left as accepted" in w for w in result.warnings)
    ok = _apply(
        [settled],
        [{"id": "D-001", "status": "rejected", "evidence": "yes, go with sqlite"}],
    )
    assert ok.changes[0].record.status == "rejected"


def test_superseded_cannot_be_set_directly() -> None:
    result = _apply(
        [_rec("D-001", "accepted")], [{"id": "D-001", "status": "superseded"}]
    )
    assert result.changes == []
    assert any("set by alkham" in w for w in result.warnings)


# ── A quote must approve: questions, suggestions and "no" never count ────────

APPROVING = [
    ("خلنا على ملفات JSON حاليًا، اعتمدها", "خلنا على ملفات JSON حاليًا، اعتمدها."),
    ("approved", "SQLite with FTS5. Approved."),
    ("ok go with SQLite", "ok go with SQLite"),
    ("موافق على SQLite", "موافق على SQLite"),
    ("لا بأس، اعتمد SQLite", "لا بأس، اعتمد SQLite"),
    ("ما عندي مانع ننتقل لـ SQLite", "ما عندي مانع ننتقل لـ SQLite"),
    ("no, let's go with JSON", "no, let's go with JSON"),
    ("لو سمحت اعتمد SQLite", "لو سمحت اعتمد SQLite"),
]
NOT_APPROVING = [
    ("وش رايك نجرب Meilisearch", "وش رايك نجرب Meilisearch؟", QUESTION),
    ("use Meilisearch", "should we use Meilisearch", QUESTION),
    ("we go with redis", "Maybe we go with redis", QUESTION),
    ("approve", "Can we approve Meilisearch?", QUESTION),
    ("don't approve it", "Please don't approve it yet.", NEGATED),
    ("تعتمدها", "لا تعتمدها الحين", NEGATED),
    ("موافق على SQLite", "مو موافق على SQLite", NEGATED),
    ("going with Meilisearch", "I'm not going with Meilisearch", NEGATED),
    ("Meilisearch looks interesting", "Meilisearch looks interesting", NO_APPROVAL),
    ("Meilisearch", "I never wrote this", NOT_FOUND),
]


def test_approving_quotes_are_accepted() -> None:
    for evidence, said in APPROVING:
        assert approval_verdict(evidence, [said]) == APPROVES, said


def test_questions_suggestions_and_no_are_not_approvals() -> None:
    for evidence, said, expected in NOT_APPROVING:
        assert approval_verdict(evidence, [said]) == expected, said


def test_quoting_a_question_keeps_the_decision_proposed() -> None:
    drafts = [
        {
            "kind": "decision",
            "title": "Use Meilisearch",
            "status": "accepted",
            "evidence": "should we use Meilisearch",
        }
    ]
    result = _apply([], drafts, humans=["should we use Meilisearch?"])
    record = result.changes[0].record
    assert record.status == "proposed" and record.approval == UNVERIFIED
    assert record.evidence == ""
    assert any("question" in w for w in result.warnings)


def test_quoting_a_no_cannot_accept_an_existing_proposal() -> None:
    proposed = Record("D-001", "decision", "Use Meilisearch", "proposed", "demo")
    drafts = [{"id": "D-001", "status": "accepted", "evidence": "approve it"}]
    result = _apply([proposed], drafts, humans=["Don't approve it yet"])
    assert result.changes == []
    assert any("say no" in w for w in result.warnings)
