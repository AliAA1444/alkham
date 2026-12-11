#!/usr/bin/env bash
# Decision-memory demo on a throwaway vault. Touches nothing outside a temp dir:
# it uses its own ALKHAM_CONFIG, so your real config and vault are not read.
#
#   bash examples/decision-memory/run_demo.sh            # temp dir, removed after
#   KEEP=1 bash examples/decision-memory/run_demo.sh     # keep it to open in Obsidian
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
FIX="$REPO/tests/fixtures/decisions"
DEMO="$(mktemp -d)"
[ "${KEEP:-}" = "1" ] || trap 'rm -rf "$DEMO"' EXIT

VAULT="$DEMO/vault"
PROJECT="$VAULT/10-Projects/souq-app"
mkdir -p "$VAULT/.obsidian" "$PROJECT"

# A note that was already in the vault before alkham knew about decisions.
cat > "$PROJECT/Payments.md" <<'NOTE'
---
type: decision
status: accepted
title: الدفع عبر صفحة الدفع المستضافة من البنك
date: 2026-10-15
---
# الدفع عبر صفحة الدفع المستضافة من البنك

## Why

ما نخزن بيانات البطاقات عندنا أبدًا.
NOTE

cat > "$DEMO/config.yaml" <<CFG
output: {flavor: obsidian, base_path: "$VAULT"}
sources: [claude-code]
claude_projects_dir: "$DEMO/none"
min_messages: 1
CFG
export ALKHAM_CONFIG="$DEMO/config.yaml"

echo "== 1. Capture three sessions (each ends with /close's alkham-records block)"
for s in s1-json-storage s2-move-to-sqlite s3-meilisearch-idea; do
  alkham sync -t "$FIX/$s.jsonl"
done

echo; echo "== 2. What a new agent sees (alkham brief --compact, run from the project folder)"
mkdir -p "$DEMO/code/souq-app"
(cd "$DEMO/code/souq-app" && alkham brief --compact)

echo; echo "== 3. Find the approved decision and why (Arabic query)"
alkham recall "بحث نصي" --project souq-app

echo; echo "== 4. The old decision note now points to its replacement"
sed -n '/^# D-001/,/^## Why/p' "$PROJECT"/decisions/D-001-*.md

echo; echo "Vault: $VAULT"
[ "${KEEP:-}" = "1" ] && echo "Open it in Obsidian (Open folder as vault) and start at 10-Projects/souq-app/souq-app-BRIEF.md"
