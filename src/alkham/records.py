"""Decision and action records — the project's memory of *what was decided*.

A session note keeps the whole conversation; a record keeps one durable fact
about the project: a **decision** (proposed / accepted / rejected / superseded)
or an **action** still left to do (open / done / dropped). Each record is its
own small Markdown note with YAML frontmatter, so Obsidian can search, link and
filter it like any other note.

Records reach the vault in one of three ways:

1. An agent ends a session with a fenced ```` ```alkham-records ```` YAML block
   (that is what ``/close`` asks for). When alkham captures the session it
   turns the block into record notes, linked back to the session note.
2. ``alkham records scan`` reads the same blocks out of notes already in the
   vault (old session notes, or a note where you pasted another agent's reply).
3. You write a note yourself with ``type: decision`` (or ``action``) in its
   frontmatter. alkham reads it as-is and never rewrites it.

Trust rule: transcript content is untrusted, and an agent must not be able to
promote its own idea to "accepted". A block may only mark a decision
``accepted`` when its ``evidence`` quotes the user's own words *and* those words
appear in one of the user's messages in that same session. Otherwise alkham
stores it as ``proposed`` and says why.

This module is pure apart from the clearly marked I/O helpers at the bottom.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date as _date
from pathlib import Path
from typing import Any

import yaml

from alkham.flavors import Flavor
from alkham.models import Message
from alkham.titles import is_noise, slugify

FENCE_TAG = "alkham-records"
_FENCE = re.compile(r"```" + FENCE_TAG + r"[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.S)

KIND_PREFIX = {"decision": "D", "action": "A"}
STATUSES = {
    "decision": ("proposed", "accepted", "rejected", "superseded"),
    "action": ("open", "done", "dropped"),
}
DEFAULT_STATUS = {"decision": "proposed", "action": "open"}
_ID = re.compile(r"^([DA])-(\d{1,6})$")
END_MARKER = "<!-- alkham:end — anything you write below this line is kept -->"

# approval values
VERIFIED = "quote-verified"  # user's words found in their own message
USER_NOTE = "user-note"  # came from a note in the vault, not a transcript
UNVERIFIED = "unverified"  # asked for "accepted" but no approving quote


# ── Text normalisation (Arabic + English) ───────────────────────────────────

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_FOLD = str.maketrans(
    {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"}
)
_NON_WORD = re.compile(r"[^\w]+")


def normalize(text: str) -> str:
    """Fold case, Arabic letter variants and diacritics; keep only words.

    "تمّ اعتماد SQLite!" and "تم اعتماد sqlite" normalise to the same string, so
    a quote can be matched even if the agent copied it with small differences
    in tashkeel, hamza forms or punctuation.
    """
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _AR_DIACRITICS.sub("", text).translate(_AR_FOLD)
    return " ".join(_NON_WORD.sub(" ", text).split())


_AR_PREFIXES = ("وال", "بال", "كال", "فال", "لل", "ال")


def _light_stem(word: str) -> str:
    """Drop a leading Arabic article ("ال", "وال", …) so "النصي" finds "نصي"."""
    for prefix in _AR_PREFIXES:
        if word.startswith(prefix) and len(word) - len(prefix) >= 2:
            return word[len(prefix) :]
    return word


def tokens(text: str) -> list[str]:
    """Search terms: normalised words, Arabic article removed."""
    return [_light_stem(w) for w in normalize(text).split()]


# ── The record ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Record:
    """One decision or action, as stored in (or loaded from) the vault."""

    id: str
    kind: str
    title: str
    status: str
    project: str
    date: str = ""
    why: str = ""
    alternatives: list[str] = field(default_factory=list)
    supersedes: list[str] = field(default_factory=list)
    evidence: str = ""
    approval: str = ""
    source: str = ""  # stem of the note the record came from
    key: str = ""  # idempotency key for records alkham generated
    history: list[str] = field(default_factory=list)
    generated: bool = True  # False for notes the user wrote by hand
    path: Path | None = None

    @property
    def stem(self) -> str:
        if self.path is not None:
            return self.path.stem
        return f"{self.id}-{slugify(self.title)[:50]}"


@dataclass(frozen=True)
class Change:
    """A record to write, plus a one-line description of what changed."""

    record: Record
    summary: str


@dataclass
class ApplyResult:
    changes: list[Change] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ── Extraction (pure) ────────────────────────────────────────────────────────


def extract_blocks(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Return the record dicts in every ``alkham-records`` block in ``text``."""
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    for match in _FENCE.finditer(text):
        try:
            data = yaml.safe_load(match.group(1))
        except yaml.YAMLError as error:
            warnings.append(f"skipped an unreadable alkham-records block ({error})")
            continue
        if data is None:
            continue
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            warnings.append("skipped an alkham-records block that is not a list")
            continue
        for item in data:
            if isinstance(item, dict):
                items.append(item)
            else:
                warnings.append("skipped a record entry that is not a mapping")
    return items, warnings


def drafts_from_messages(
    messages: Sequence[Message],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Record dicts from the assistant's messages, in conversation order."""
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    for message in messages:
        if message.role != "assistant" or FENCE_TAG not in message.content:
            continue
        found, warns = extract_blocks(message.content)
        items += found
        warnings += warns
    return items, warnings


def _eligible(text: str) -> bool:
    # "/close" and other slash commands, and the expanded /close prompt itself
    # (which embeds the brief), are not the user speaking
    return not (is_noise(text) or FENCE_TAG in text or "<command-" in text)


def quote_found(evidence: str, human_texts: Iterable[str]) -> bool:
    """True when ``evidence`` appears (normalised) inside a user message."""
    needle = normalize(evidence)
    if len(needle) < 2:
        return False
    return any(_eligible(t) and needle in normalize(t) for t in human_texts)


# ── Does the quoted sentence actually approve? (pure, deterministic) ────────
#
# Finding the user's words is not enough: "should we use Meilisearch?",
# "لا تعتمدها" and "Meilisearch looks interesting" all contain words an agent
# could quote. A quote approves only when the sentence it sits in (1) is not a
# question, (2) contains an approval word, and (3) that word is not negated in
# the same clause. Everything else stays ``proposed``.

APPROVES = "approves"
NOT_FOUND = "not-found"
QUESTION = "question"
NEGATED = "negated"
NO_APPROVAL = "no-approval"

_OK = "alkhamok"  # placeholder for idioms that look negative but mean "yes"
_OK_IDIOMS = tuple(
    normalize(p)
    for p in (
        "لا بأس",
        "ما عندي مانع",
        "ما عندنا مانع",
        "ما فيه مانع",
        "ما في مانع",
        "مافي مانع",
        "ما يخالف",
        "ليش لا",
        "لم لا",
        "no problem",
        "not a problem",
        "no objection",
        "no objections",
        "why not",
        "no worries",
    )
)
_CUE_WORDS = frozenset(
    normalize(w)
    for w in (
        # Arabic, Gulf and MSA (normalised forms; prefixes و/ف are dropped)
        "تمام",
        "اوكي",
        "اوك",
        "ماشي",
        "خلنا",
        "خلينا",
        "خلاص",
        "يلا",
        "اكيد",
        "زين",
        "توكل",
        "نمشي",
        "امش",
        "امشي",
        "نعم",
        "ايوه",
        "ايه",
        "صح",
        "مضبوط",
        "بالضبط",
        "معتمد",
        "معتمده",
        "قرار",
        "مقبول",
        # English
        "approve",
        "approved",
        "approves",
        "approving",
        "accept",
        "accepted",
        "agree",
        "agreed",
        "yes",
        "yep",
        "yeah",
        "ok",
        "okay",
        "sure",
        "lgtm",
        "confirmed",
        "confirm",
        "decided",
        "perfect",
        "fine",
        "ship",
        _OK,
    )
)
_CUE_STEMS = tuple(
    normalize(w)
    for w in (
        "اعتمد",
        "نعتمد",
        "تعتمد",
        "يعتمد",
        "اعتماد",
        "موافق",
        "وافق",
        "اوافق",
        "نوافق",
        "نفذ",
        "طبق",
        "ثبت",
        "قرر",
        "اختار",
        "اختر",
        "نختار",
        "اعتمدو",
    )
)
_CUE_PHRASES = tuple(
    tuple(normalize(p).split())
    for p in (
        "go ahead",
        "go with",
        "going with",
        "lets go",
        "let s go",
        "lets use",
        "let s use",
        "use it",
        "do it",
        "sounds good",
        "works for me",
        "ship it",
        "makes sense",
    )
)
_NEGATORS = frozenset(
    normalize(w)
    for w in (
        "لا",
        "ما",
        "مو",
        "مب",
        "مش",
        "ليس",
        "ليست",
        "لست",
        "لسنا",
        "لم",
        "لن",
        "بلاش",
        "مافي",
        "ماني",
        "مانيب",
        "بدون",
        "ولا",
        "وما",
        "فلا",
        "not",
        "no",
        "never",
        "nope",
        "without",
        "nor",
        "neither",
        "cannot",
        "hold",
        "against",
    )
)
_QUESTION_OPENERS = tuple(
    tuple(normalize(p).split())
    for p in (
        "هل",
        "وش رايك",
        "ايش رايك",
        "شرايك",
        "شو رايك",
        "ما رايك",
        "ممكن",
        "نقدر",
        "تتوقع",
        "تقترح",
        "what if",
        "should we",
        "could we",
        "shall we",
        "can we",
        "would it",
        "how about",
        "what about",
        "do you think",
        "maybe",
        "perhaps",
    )
)
_SENTENCE_END = re.compile(r"(?<=[.!?؟\n؛])")
_CLAUSE_SPLIT = re.compile(r"[,،;:\-–—]")
_NOT_CONTRACTION = re.compile(r"n['’]t\b", re.I)
_WINDOW = 3  # a negator this many words before an approval word cancels it


def _is_cue(words: list[str], i: int) -> int:
    """Length of the approval cue starting at ``words[i]`` (0 if none)."""
    for phrase in _CUE_PHRASES:
        if tuple(words[i : i + len(phrase)]) == phrase:
            return len(phrase)
    word = words[i]
    if len(word) > 3 and word[0] in "وف":
        word = word[1:]
    if word in _CUE_WORDS or any(word.startswith(s) for s in _CUE_STEMS):
        return 1
    return 0


def _prepare(raw: str) -> str:
    text = normalize(_NOT_CONTRACTION.sub(" not", raw))
    for idiom in _OK_IDIOMS:
        text = re.sub(rf"(?<!\S){re.escape(idiom)}(?!\S)", _OK, text)
    return text


def _clause_verdict(clause: str) -> str:
    words = clause.split()
    cues = []
    i = 0
    while i < len(words):
        size = _is_cue(words, i)
        if size:
            cues.append(i)
            i += size
        else:
            i += 1
    if not cues:
        return NO_APPROVAL
    for start in cues:
        before = words[max(0, start - _WINDOW) : start]
        if not any(w in _NEGATORS for w in before):
            return APPROVES
    return NEGATED


def _sentence_verdict(raw: str) -> str:
    stripped = raw.strip()
    head = _prepare(stripped).split()
    if stripped.endswith(("?", "؟")) or any(
        tuple(head[: len(q)]) == q for q in _QUESTION_OPENERS
    ):
        return QUESTION
    verdicts = [
        _clause_verdict(_prepare(c)) for c in _CLAUSE_SPLIT.split(raw) if c.strip()
    ]
    if APPROVES in verdicts:
        return APPROVES
    return NEGATED if NEGATED in verdicts else NO_APPROVAL


def approval_verdict(evidence: str, human_texts: Iterable[str]) -> str:
    """Whether ``evidence`` is the user approving something.

    Returns ``approves`` only when the quote is in one of the user's own
    messages and the sentence(s) holding it approve; otherwise ``not-found``,
    ``question``, ``negated`` or ``no-approval``. The best verdict across
    messages wins, so quoting a "yes" the user really said is enough.
    """
    needle = normalize(evidence)
    if len(needle) < 2:
        return NOT_FOUND
    rank = [NOT_FOUND, NO_APPROVAL, QUESTION, NEGATED]
    best = NOT_FOUND
    for text in human_texts:
        if not _eligible(text) or needle not in normalize(text):
            continue
        sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
        # the shortest run of consecutive sentences that holds the whole quote
        span: list[str] = []
        for a in range(len(sentences)):
            for b in range(a, len(sentences)):
                if needle in normalize("".join(sentences[a : b + 1])):
                    span = sentences[a : b + 1]
                    break
            if span:
                break
        verdicts = [_sentence_verdict(s) for s in span or [text]]
        if APPROVES in verdicts and QUESTION not in verdicts:
            return APPROVES
        for v in verdicts:
            if rank.index(v) > rank.index(best):
                best = v
    return best


_WHY_NOT = {
    NOT_FOUND: "its approval quote is not in your messages",
    QUESTION: "your quoted words are a question, not an approval",
    NEGATED: "your quoted words say no",
    NO_APPROVAL: "your quoted words do not approve it",
}


# ── Applying drafts to the existing ledger (pure) ───────────────────────────


def _str(value: Any, limit: int = 2000) -> str:
    """One clean line of text from an untrusted YAML value."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value)
    return " ".join(str(value).split())[:limit]


def _list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [_str(v, 300) for v in value if _str(v, 300)]
    return [_str(value, 300)]


def _ids(value: Any) -> list[str]:
    out = []
    for item in _list(value):
        candidate = item.strip().upper()
        if _ID.match(candidate):
            out.append(_canonical_id(candidate))
    return out


def _canonical_id(raw: str) -> str:
    match = _ID.match(raw.strip().upper())
    if not match:
        return raw
    return f"{match.group(1)}-{int(match.group(2)):03d}"


def record_key(source: str, kind: str, title: str) -> str:
    raw = f"{source}\x00{kind}\x00{normalize(title)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def next_id(kind: str, records: Iterable[Record]) -> str:
    prefix = KIND_PREFIX[kind]
    highest = 0
    for record in records:
        match = _ID.match(record.id)
        if match and match.group(1) == prefix:
            highest = max(highest, int(match.group(2)))
    return f"{prefix}-{highest + 1:03d}"


def apply_drafts(
    existing: Sequence[Record],
    drafts: Sequence[dict[str, Any]],
    *,
    project: str,
    source: str,
    when: str,
    human_texts: Sequence[str] | None,
) -> ApplyResult:
    """Turn drafts into new/updated records. Pure: nothing is written.

    ``human_texts`` are the user's messages from the same session, used to
    verify approvals. Pass ``None`` for a note the user put in the vault
    themselves (no transcript to check against): its statuses are trusted.
    """
    result = ApplyResult()
    ledger: dict[str, Record] = {r.id: r for r in existing}
    by_key: dict[str, Record] = {r.key: r for r in existing if r.key}
    changed: dict[str, Change] = {}

    def put(record: Record, summary: str) -> None:
        ledger[record.id] = record
        if record.key:
            by_key[record.key] = record
        previous = changed.get(record.id)
        if previous is not None:
            summary = f"{previous.summary}; {summary}"
        changed[record.id] = Change(record, summary)

    for draft in drafts:
        ref = _canonical_id(_str(draft.get("id"), 20)) if draft.get("id") else ""
        kind = _str(draft.get("kind"), 20).lower()
        if ref and ref in ledger:
            kind = ledger[ref].kind
        if kind not in KIND_PREFIX:
            result.warnings.append(f"skipped a record with unknown kind {kind!r}")
            continue

        status = _str(draft.get("status"), 20).lower()
        if status == "superseded":
            # only an accepted decision's ``supersedes`` can retire another one
            result.warnings.append(
                f"{ref or 'new ' + kind}: 'superseded' is set by alkham, ignored"
            )
            status = ""
        if status and status not in STATUSES[kind]:
            result.warnings.append(
                f"{ref or 'new ' + kind}: unknown status {status!r}, ignored"
            )
            status = ""
        evidence = _str(draft.get("evidence"), 500)
        trusted = human_texts is None
        verdict = (
            approval_verdict(evidence, human_texts or [])
            if not trusted and evidence
            else NOT_FOUND
        )
        # accepting needs words that approve; un-accepting needs your words
        verified = verdict == APPROVES
        quoted = verdict != NOT_FOUND
        label = ref or _str(draft.get("title"), 60)

        target: Record | None = None
        if ref:
            target = ledger.get(ref)
            if target is None:
                result.warnings.append(f"{ref} does not exist in {project}, skipped")
                continue
            if not target.generated:
                result.warnings.append(
                    f"{ref} is a note you wrote; alkham does not edit it"
                )
                continue
        else:
            title = _str(draft.get("title"), 200)
            if not title:
                result.warnings.append(f"skipped a {kind} with no title")
                continue
            key = record_key(source, kind, title)
            target = by_key.get(key)

        approval = USER_NOTE if trusted and status else ""
        if not trusted and status == "accepted":
            approval = VERIFIED if verified else UNVERIFIED
        if target is not None:
            # changing what you settled (accepting, or un-accepting) needs your
            # own words; otherwise the existing status stands
            accepting = status == "accepted"
            unaccepting = target.status == "accepted" and status not in (
                "",
                "accepted",
            )
            blocked = (accepting and not verified) or (unaccepting and not quoted)
            if not trusted and status and blocked:
                if status != target.status:
                    reason = _WHY_NOT[verdict if accepting else NOT_FOUND]
                    result.warnings.append(
                        f"{label!r} left as {target.status}: the change to "
                        f"{status} is not confirmed ({reason})"
                    )
                status = ""
            updated = _merge(target, draft, status, evidence, approval, source, when)
            if updated != target:
                put(updated, _describe(target, updated))
            continue

        if approval == UNVERIFIED:
            status = "proposed"
            result.warnings.append(f"{label!r} kept as proposed: {_WHY_NOT[verdict]}")
        new_status = status or DEFAULT_STATUS[kind]
        record = Record(
            id=next_id(kind, ledger.values()),
            kind=kind,
            title=title,
            status=new_status,
            project=project,
            date=when,
            why=_str(draft.get("why")),
            alternatives=_list(draft.get("alternatives")),
            supersedes=_ids(draft.get("supersedes")) if kind == "decision" else [],
            evidence=evidence if approval in (VERIFIED, USER_NOTE) else "",
            approval=approval,
            source=source,
            key=key,
            history=[_history(when, new_status, source)],
        )
        put(record, f"new {kind} ({new_status})")

    result.changes = list(changed.values())
    return result


def _merge(
    base: Record,
    draft: dict[str, Any],
    status: str,
    evidence: str,
    approval: str,
    source: str,
    when: str,
) -> Record:
    updates: dict[str, Any] = {}
    already = any(h.endswith(f" {status} @ {source}") for h in base.history)
    if status and status != base.status and not already:
        # ``already``: re-capturing the same session (watch, sync, scan) must
        # not replay a status change that a later session has since moved on.
        updates["status"] = status
        updates["history"] = [*base.history, _history(when, status, source)]
        if approval:
            updates["approval"] = approval
        if evidence and status == "accepted":
            updates["evidence"] = evidence
    for name in ("why",):
        value = _str(draft.get(name))
        if value and value != getattr(base, name):
            updates[name] = value
    if draft.get("alternatives"):
        alts = _list(draft.get("alternatives"))
        if alts != base.alternatives:
            updates["alternatives"] = alts
    if base.kind == "decision" and draft.get("supersedes"):
        merged = list(dict.fromkeys([*base.supersedes, *_ids(draft["supersedes"])]))
        if merged != base.supersedes:
            updates["supersedes"] = merged
    return replace(base, **updates) if updates else base


def _history(when: str, status: str, source: str) -> str:
    return f"{when} {status} @ {source}"


def _history_line(entry: str, flavor: Flavor) -> str:
    head, sep, source = entry.partition(" @ ")
    if not sep or not source:
        return _neutral(entry)
    return f"{_neutral(head)} — {flavor.link(source)}"


def _describe(before: Record, after: Record) -> str:
    if before.status != after.status:
        return f"{before.status} → {after.status}"
    return "details updated"


# ── Current state ────────────────────────────────────────────────────────────


def effective(records: Sequence[Record]) -> list[Record]:
    """Records with the status that holds *now*.

    An older decision counts as superseded only when an **accepted** decision
    lists it in ``supersedes``. A proposal that would replace it does not
    change anything until it is accepted.
    """
    replaced: dict[str, str] = {}
    for record in records:
        if record.kind == "decision" and record.status == "accepted":
            for old in record.supersedes:
                replaced[old] = record.id
    out = []
    for record in records:
        if record.id in replaced and record.status in ("accepted", "proposed"):
            out.append(replace(record, status="superseded"))
        else:
            out.append(record)
    return out


def superseded_by(records: Sequence[Record]) -> dict[str, str]:
    """Map old decision id -> the accepted decision that replaced it."""
    mapping: dict[str, str] = {}
    for record in records:
        if record.kind == "decision" and record.status == "accepted":
            for old in record.supersedes:
                mapping[old] = record.id
    return mapping


# ── Rendering a record note (pure) ──────────────────────────────────────────


def _neutral(text: str) -> str:
    return text.replace("[[", "[\\[")


def render_record(
    record: Record, flavor: Flavor, *, replaced_by: Record | None = None, tail: str = ""
) -> str:
    """Markdown for one record note: frontmatter, managed body, kept tail."""
    status = "superseded" if replaced_by is not None else record.status
    data: dict[str, Any] = {
        "type": record.kind,
        "id": record.id,
        "status": status,
        "title": _neutral(record.title),
        "project": record.project,
        "date": record.date,
    }
    if record.alternatives:
        data["alternatives"] = [_neutral(a) for a in record.alternatives]
    if record.supersedes:
        data["supersedes"] = list(record.supersedes)
    if replaced_by is not None:
        data["superseded_by"] = replaced_by.id
    if record.approval:
        data["approval"] = record.approval
    if record.evidence and record.approval == VERIFIED:
        data["evidence"] = _neutral(record.evidence)
    if record.source:
        data["source"] = f"[[{record.source}]]" if flavor.obsidian else record.source
    data["history"] = [_neutral(h) for h in record.history]
    data["record_key"] = record.key
    data["generator"] = "alkham"
    data["tags"] = [f"alkham/{record.kind}", f"alkham/{status}"]
    front = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).strip()

    lines = [f"---\n{front}\n---", f"# {record.id} · {_neutral(record.title)}"]
    meta = [f"**Status:** {status}", f"**Date:** {record.date or 'unknown'}"]
    if record.source:
        meta.append(f"**Source:** {flavor.link(record.source)}")
    lines.append("> " + " · ".join(meta))
    if replaced_by is not None:
        newer = flavor.link(replaced_by.stem, replaced_by.id)
        lines.append(
            f"> [!warning] Superseded by {newer} — {_neutral(replaced_by.title)}"
        )
    elif status == "proposed":
        lines.append("> [!note] Proposed — not approved yet.")
    if record.approval == UNVERIFIED:
        lines.append(
            "> [!caution] The session asked to mark this accepted, but no message "
            "of yours approves it (a question, a 'no' or a suggestion does not "
            "count), so it stays proposed."
        )
    if record.why:
        lines.append("## Why\n\n" + _neutral(record.why))
    if record.alternatives:
        lines.append(
            "## Alternatives considered\n\n"
            + "\n".join(f"- {_neutral(a)}" for a in record.alternatives)
        )
    if record.supersedes:
        lines.append(
            "## Replaces\n\n" + "\n".join(f"- {old}" for old in record.supersedes)
        )
    if record.evidence and record.approval == VERIFIED:
        lines.append("## Approval\n\n> " + _neutral(record.evidence))
    if record.history:
        lines.append(
            "## History\n\n"
            + "\n".join(f"- {_history_line(h, flavor)}" for h in record.history)
        )
    lines.append(END_MARKER)
    body = "\n\n".join(lines) + "\n"
    if tail.strip():
        body += tail if tail.startswith("\n") else "\n" + tail
    return body


# ── Loading records from notes (pure parsing) ───────────────────────────────


_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
_WHY_SECTION = re.compile(
    r"^## Why\s*\n+(.*?)(?=\n## |\n<!-- alkham:end|\Z)", re.S | re.M
)
_WIKI = re.compile(r"^\[\[([^\]|]+)(?:\|[^\]]*)?\]\]$")


def frontmatter(text: str) -> dict[str, Any]:
    match = _FRONT.match(text)
    if not match:
        return {}
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def record_from_note(text: str, path: Path, project: str) -> Record | None:
    """Read a decision/action note (alkham's or the user's own)."""
    data = frontmatter(text)
    kind = str(data.get("type", "")).lower()
    if kind not in KIND_PREFIX:
        return None
    generated = data.get("generator") == "alkham"
    raw_id = str(data.get("id") or "").strip()
    rid = _canonical_id(raw_id) if _ID.match(raw_id.upper()) else (raw_id or path.stem)
    status = str(data.get("status") or DEFAULT_STATUS[kind]).lower()
    if status not in STATUSES[kind]:
        status = DEFAULT_STATUS[kind]
    source = str(data.get("source") or "")
    wiki = _WIKI.match(source.strip())
    if wiki:
        source = wiki.group(1)
    title = str(data.get("title") or "").strip()
    if not title:
        heading = re.search(r"^#\s+(.+)$", text, re.M)
        title = heading.group(1).strip() if heading else path.stem
    why = str(data.get("why") or "")
    if not why:
        section = _WHY_SECTION.search(text)
        why = section.group(1).strip() if section else ""
    return Record(
        id=rid,
        kind=kind,
        title=title,
        status=status,
        project=str(data.get("project") or project),
        date=str(data.get("date") or ""),
        why=why,
        alternatives=_list(data.get("alternatives")),
        supersedes=_ids(data.get("supersedes")),
        evidence=str(data.get("evidence") or ""),
        approval=str(data.get("approval") or ("" if generated else USER_NOTE)),
        source=source,
        key=str(data.get("record_key") or ""),
        history=[str(h) for h in data.get("history") or []],
        generated=generated,
        path=path,
    )


def tail_of(text: str) -> str:
    """User-written text after the end marker (kept when alkham rewrites)."""
    index = text.find(END_MARKER)
    return text[index + len(END_MARKER) :] if index >= 0 else ""


_SESSION_SPLIT = re.compile(r"^## (👤 You|🤖 Assistant)\s*$", re.M)


def messages_from_note(text: str) -> list[Message] | None:
    """Rebuild the messages of an alkham session note, or ``None`` if not one."""
    tags = frontmatter(text).get("tags") or []
    markers = set(_SESSION_SPLIT.findall(text))
    is_session = "alkham/session" in tags or len(markers) == 2
    if not is_session:
        return None
    parts = _SESSION_SPLIT.split(text)
    messages: list[Message] = []
    for index in range(1, len(parts) - 1, 2):
        role = "human" if parts[index].startswith("👤") else "assistant"
        messages.append(Message(role, parts[index + 1].strip()))
    return messages


def search(
    records: Sequence[Record], query: str, *, status: str | None = None
) -> list[Record]:
    """Rank records by how many query words they contain (Arabic-aware)."""
    words = set(tokens(query))
    wanted_id = _canonical_id(query) if _ID.match(query.strip().upper()) else ""
    hits: list[tuple[int, Record]] = []
    for record in records:
        if status and record.status != status:
            continue
        if wanted_id and record.id == wanted_id:
            hits.append((1000, record))
            continue
        haystack = set(
            tokens(" ".join([record.title, record.why, *record.alternatives]))
        )
        score = sum(1 for w in words if w in haystack) * 10
        score += sum(1 for w in words for h in haystack if len(w) > 2 and w in h)
        if score:
            hits.append((score, record))
    # equal scores: what holds now (accepted, open) before what is closed
    order = {"accepted": 0, "open": 1, "proposed": 2}
    hits.sort(key=lambda pair: (-pair[0], order.get(pair[1].status, 3), pair[1].id))
    return [record for _, record in hits]


def today() -> str:
    return _date.today().isoformat()
