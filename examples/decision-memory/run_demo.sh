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

echo "== 1. Capture four sessions (each ends with /close's alkham-records block)"
for s in s1-json-storage s2-move-to-sqlite s3-meilisearch-idea s4-redis-question; do
  alkham sync -t "$FIX/$s.jsonl"
done

echo; echo "== 2. What a new agent session starts with (alkham resume, run from the project folder)"
mkdir -p "$DEMO/code/souq-app"
(cd "$DEMO/code/souq-app" && alkham resume)

echo; echo "== 3. Find the approved decision and why (Arabic query)"
alkham recall "بحث نصي" --project souq-app

echo; echo "== 4. The old decision note now points to its replacement"
sed -n '/^# D-001/,/^## Why/p' "$PROJECT"/decisions/D-001-*.md

echo; echo "== 5. Quoting the user's own \"don't approve it\" does not approve it"
sed -n '/^# D-004/,/^## Why/p' "$PROJECT"/decisions/D-004-*.md

echo; echo "== 6. The project MOC in Obsidian starts with the brief and the table view"
sed -n '1,5p' "$PROJECT/souq-app-MOC.md"

echo; echo "== 7. Outside any project the SessionStart hook stays silent"
(cd "$DEMO" && alkham resume --hook && echo "(no output, exit 0)")

echo; echo "Vault: $VAULT"
if [ "${KEEP:-}" = "1" ]; then
  echo "Open it in Obsidian (Open folder as vault) and start at 10-Projects/souq-app/souq-app-MOC.md"
fi
