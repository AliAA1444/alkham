# Changelog

All notable changes to `alkham` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and this project adheres to
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.0] — 2026-12-12

### Added
- **Decision memory.** `/close` now asks the agent for one `alkham-records`
  YAML block. On capture alkham turns it into decision notes (proposed /
  accepted / rejected / superseded) and action notes (open / done / dropped)
  under `<project>/decisions/`, each linked to its session.
- **Approval check.** An `accepted` decision must quote the user's own words
  from that session, and the quoted sentence must actually approve: a
  question ("should we…?", "وش رايك…؟"), a suggestion ("maybe…"), or a
  negated approval ("don't approve it", "لا تعتمدها", "مو موافق") keeps it
  `proposed`. Idioms such as "لا بأس" and "ما عندي مانع" count as yes.
  Blocks pasted into a note from another agent can never approve.
- `<project>-BRIEF.md`, linked first from the MOC, and
  `<project>-decisions.base`, an Obsidian Bases table view (Accepted /
  Proposed / Open / Changed), linked second.
- `alkham resume`: the compact brief plus the newest session notes, for a new
  agent session. `--hook` prints nothing outside a known project.
- `alkham install-hook`: adds `alkham resume --hook` as a Claude Code
  SessionStart hook (global, or `--here` for one project).
- `alkham install-skill`: installs the `alkham-memory` Claude Code skill.
- `alkham brief`, `alkham recall` (Arabic-aware search by words or id) and
  `alkham records scan` (reuse blocks and `type: decision` notes already in
  the vault).
- `--print` on every installer. Installers keep a dated `.bak-…` copy of a
  file you changed instead of overwriting it.

### Fixed
- CI: Python 3.9 on Linux now runs on `ubuntu-22.04`, because the newest
  Ubuntu image has no 3.9 build. Python 3.9 stays supported.

### Notes
- Uses the existing `features.artifact_extraction` toggle; with it off,
  capture behaves as in 0.2.0.
- The publish workflow now runs the tests before uploading to PyPI.

## [0.2.0] — 2026-06-04

### Added
- **`alkham watch`** — a background daemon (watchdog) that auto-captures each
  session the moment its transcript goes quiet. Race-safe by construction:
  debounce-on-stability + the parsers' malformed-line tolerance + idempotent
  writes mean a too-early partial capture is simply overwritten by the complete
  one. Install with the `watch` extra: `pip install 'alkham[watch]'`.
- **Parser-driven discovery** — each parser registers where its transcripts
  live, so `find_transcripts` is no longer hard-coded; adding a tool is now
  zero-core-change end-to-end (not just the parse step).

### Notes
- OpenAI Codex CLI and Cursor parsers are planned for v0.3.0 (pending real
  session samples to verify their on-disk formats).

## [0.1.0] — 2026-06-03

### Added
- Library-first parsing engine with a pluggable `TranscriptParser` seam and an
  import-populated registry (`get_parser_for` / `register`).
- **Claude Code** (`*.jsonl`) and **Aider** (`.aider.chat.history.md`) parsers —
  the multi-tool moat. The Aider parser splits the append-only history into
  per-session notes with stable, append-safe ids (idempotent re-sync).
- Vault-agnostic output: `obsidian` and `plain` flavors.
- Independently toggleable routing, Auto-MOC, tagging, and frontmatter.
- Security hardening for untrusted transcripts: path-traversal sanitization
  with a containment backstop, and `[[wikilink]]` / `![[embed]]` / YAML
  frontmatter injection neutralization.
- `alkham` CLI: `init`, `sync`, `backfill`, `config`, `moc`,
  `install-close-command`.
- CI across macOS, Linux, and Windows (Python 3.9–3.12); PyPI publishing via
  Trusted Publishing (OIDC).
