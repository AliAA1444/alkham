# Decision memory

> Status: released in v0.3.0.

Session notes answer *"what did we talk about?"*. Decision memory answers the
questions you have when you come back to a project after a while:

- **What did we settle on, and why?** → accepted decisions, with the reason
  and a link to the session where you approved it.
- **What changed?** → older decisions are marked superseded and point to what
  replaced them; every record keeps a dated history.
- **What is only an idea?** → proposed decisions live in their own section and
  are never shown as settled.
- **What is still left?** → open items, closed when a later session says so.

It works for you in Obsidian and for a new agent session, from the same notes.

## How it fits together

```
agent session ──/close──► one ```alkham-records``` YAML block in the last reply
        │
alkham sync / watch (unchanged capture) ──► session note (as before)
        │                                   └► decisions/D-001-….md, A-001-….md
        │                                   └► <project>-BRIEF.md (linked from MOC)
        │                                   └► <project>-decisions.base (table view)
        ▼
new session ──► alkham resume (SessionStart hook / skill) ──► accepted /
                proposed / open with ids, plus the newest session notes
```

alkham still never calls a model. The agent writes the block; alkham checks
it, files it and keeps the state straight.

### The block

```alkham-records
- kind: decision          # or: action
  title: Move product data to SQLite with FTS5
  status: accepted        # decision: proposed | accepted | rejected
                          # action: open | done | dropped
  why: JSON got slow at 50k products; FTS5 gives search with no server.
  alternatives: [Postgres]
  supersedes: [D-001]     # only takes effect once this one is accepted
  evidence: "approved: move product data to SQLite with FTS5"
- id: A-002               # update an earlier item by id
  status: done
```

### Rules alkham enforces

- **Approval must be yours, and must be an approval.** `accepted` only sticks
  when `evidence` quotes words found in one of *your* messages in that same
  session (Arabic letter forms, tashkeel and punctuation are normalised
  before matching), **and** the sentence holding those words approves:
  - a question ("should we…?", "وش رايك…؟", "هل…"), or a suggestion
    ("maybe…", "what if…", "ممكن…") is not an approval;
  - an approval word that is negated in the same clause ("don't approve it",
    "not going with", "لا تعتمدها", "مو موافق") is not an approval;
  - a sentence with no approval word at all ("Meilisearch looks
    interesting") is not an approval;
  - idioms that look negative but mean yes ("لا بأس", "ما عندي مانع",
    "no problem", "why not") do count.

  Slash commands and the expanded `/close` prompt do not count. Otherwise the
  decision is stored as `proposed`, marked `approval: unverified`, the quote
  is dropped, and capture prints why. The check is a fixed word list, not a
  model: it errs towards keeping things proposed. When it is wrong, set
  `status: accepted` in the decision note yourself.
- **Changing what you settled needs your words.** A later session can accept a
  proposal by id only with an approving quote, and can reject or drop an
  accepted decision only by quoting you. Otherwise the status stays as it
  was. `superseded` cannot be set directly.
- **Pasted replies never approve.** A block pasted into a note from another
  agent is picked up as proposals and open items only.
- **A proposal changes nothing.** An older decision becomes superseded only
  when an *accepted* decision lists it in `supersedes`.
- **Your notes are read, never rewritten.** Any note in the project folder with
  `type: decision` or `type: action` in its frontmatter is part of the ledger.
  alkham only rewrites notes it generated (`generator: alkham`), and keeps any
  text you add below their end marker.
- **Re-capturing is safe.** `watch` re-reads a growing transcript many times;
  records are keyed by session + title and a status change already applied
  from a session is never replayed, so later changes are not undone.
- **Off switch.** Records reuse the existing `features.artifact_extraction`
  toggle. Set it to `false` and capture behaves exactly as in 0.2.0.

## Try it (throwaway vault)

```bash
pip install -U alkham        # 0.3.0 or later; or `pip install -e .` in a checkout
KEEP=1 bash examples/decision-memory/run_demo.sh
```

The demo builds a temp vault and captures four synthetic sessions for a
project called `souq-app` (Arabic and English). It uses its own
`ALKHAM_CONFIG`, so your real config and vault are not touched.

| Session | What happens |
|---|---|
| 2026-11-02 | JSON files **accepted** (you said "خلنا على ملفات JSON حاليًا، اعتمدها"); importer task **opened** |
| 2026-11-20 | SQLite + FTS5 **accepted**, replacing D-001; migration task opened |
| 2026-12-05 | The agent labels Meilisearch "accepted" with a quote you never wrote, so it stays **proposed**; migration task **done** |
| 2026-12-10 | The agent marks a Redis cache "accepted" by quoting your real "لا تعتمد Redis الحين" (don't approve it now): it stays **proposed**. WebP images, which you did approve in the same message, are **accepted**; a measuring task is **opened** |

A hand-written `Payments.md` (Arabic, `type: decision`) is already in the
vault and shows up in the brief untouched.

### From Obsidian

1. Open the printed vault folder as a vault.
2. Open `10-Projects/souq-app/souq-app-MOC.md`; the first link is
   **Where things stand** (`souq-app-BRIEF.md`), the second is
   **All decisions (table)** (`souq-app-decisions.base`, needs the Bases core
   plugin, Obsidian 1.9+).
3. The brief lists D-002 and D-005 under *Accepted* with their reasons, links
   to their notes and to the sessions where you approved them. D-003 and D-004
   are under *Proposed*. A-001 and A-003 are under *Open items*. D-001 is
   under *Changed or closed*.
4. Open D-001: a warning callout says it was superseded by D-002.
5. Search works with Obsidian's own search too: `[status:accepted]`,
   `tag:#alkham/proposed`, or `[type:action] [status:open]`.

### From a new agent session

```bash
cd ~/code/souq-app            # project name = folder name, as in routing
alkham resume                 # accepted / proposed / open with ids + newest sessions
alkham recall "بحث نصي"       # find a decision by its words (Arabic or English)
alkham recall D-2             # or by id
```

To give every new session this context automatically:

- **Claude Code** — `alkham install-hook` adds `alkham resume --hook` as a
  SessionStart hook in `~/.claude/settings.json` (`--here` for one project's
  `.claude/settings.local.json`; `--print` to see the change first). Its output
  is added to the session's context; outside a known project it prints
  nothing. Your other settings are kept, and a dated `.bak-…` copy of the old
  file is saved.
- **Claude Code skill** — `alkham install-skill` installs `alkham-memory` in
  `~/.claude/skills/`, so the agent runs `alkham resume` / `alkham recall`
  itself when you ask what was decided.
- **Codex / other agents** — one line in `AGENTS.md`:
  `Before starting, run "alkham resume". Accepted decisions are settled; proposed ones are not approved.`

The brief is built from the project's decision notes only, never the whole
vault.

### Updating /close

`alkham install-close-command --print` shows the new command so you can compare
it with what you have installed before changing anything. Installing over a
`/close` you changed keeps your version as `close.md.bak-<date>`. It asks for the
block only (no prose summary) and pulls the current brief in with
`` !`alkham brief --compact` `` so the agent knows the existing ids.

## Notes from other tools

`alkham records scan --project NAME` reads `alkham-records` blocks from notes
already in the project folder: older session notes, or a note where you pasted
another agent's reply. Session notes get the same approval check as live
sessions. Blocks pasted into any other note can add proposals and open items
but never approve a decision.

## Not done yet

- Codex CLI parser (capture from Codex still needs the transcript parser).
- A model-based approval check. The word-list check is deterministic and
  errs towards "proposed"; it does not understand sarcasm or a "yes" that
  answers a different question.
- Measuring `/close` token use: not measured. The new prompt is longer than
  the old one (it embeds the brief), and its reply is limited to one YAML
  block; whether that costs more or less overall needs real transcripts.
- Inbox sessions (no project folder) keep their block in the session note;
  move the note into a project and run `alkham records scan`.
