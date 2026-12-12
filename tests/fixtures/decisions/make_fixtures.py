"""Generate the synthetic Claude Code transcripts used by the decision-memory tests.

Run: python tests/fixtures/decisions/make_fixtures.py tests/fixtures/decisions
"""
# ruff: noqa: E501

import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
CWD = "/Users/demo/code/souq-app"


def session(name, sid, day, turns):
    lines = []
    for i, (role, text) in enumerate(turns):
        ts = f"{day}T09:{i:02d}:00.000Z"
        if role == "user":
            lines.append(
                {
                    "type": "user",
                    "sessionId": sid,
                    "cwd": CWD,
                    "timestamp": ts,
                    "message": {"role": "user", "content": text},
                }
            )
        else:
            lines.append(
                {
                    "type": "assistant",
                    "sessionId": sid,
                    "cwd": CWD,
                    "timestamp": ts,
                    "message": {
                        "role": "assistant",
                        "model": "demo-model",
                        "content": [{"type": "text", "text": text}],
                    },
                }
            )
    (out / f"{name}.jsonl").write_text(
        "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
        encoding="utf-8",
    )


FENCE = "```alkham-records\n{}\n```"

session(
    "s1-json-storage",
    "demo-s1",
    "2026-11-02",
    [
        ("user", "نبدأ تطبيق سوق. وين نخزن بيانات المنتجات؟ ما نبي نعقدها بالبداية."),
        (
            "assistant",
            "Three options: JSON files in the repo, SQLite, or Postgres. JSON files are the simplest while the catalogue is small.",
        ),
        (
            "user",
            "خلنا على ملفات JSON حاليًا، اعتمدها. وبعدين نحتاج سكربت يستورد ملفات الموردين CSV.",
        ),
        ("assistant", "Done: products now load from data/products/*.json."),
        ("user", "/close"),
        (
            "assistant",
            FENCE.format("""- kind: decision
  title: Store product data in JSON files
  status: accepted
  why: Simplest option while the catalogue is small; no database to run.
  alternatives: [SQLite, Postgres]
  evidence: "خلنا على ملفات JSON حاليًا، اعتمدها"
- kind: action
  title: كتابة سكربت استيراد ملفات الموردين CSV
  status: open"""),
        ),
    ],
)

session(
    "s2-move-to-sqlite",
    "demo-s2",
    "2026-11-20",
    [
        (
            "user",
            "Search is slow now that we have 50k products in JSON. What should we do?",
        ),
        (
            "assistant",
            "SQLite with the FTS5 extension gives full-text search in one local file. Postgres would also work but needs a server.",
        ),
        (
            "user",
            "Approved: move product data to SQLite with FTS5. Keep Postgres for later if we ever need it.",
        ),
        (
            "assistant",
            "Migrated the loader to SQLite and added an FTS5 index on name and description.",
        ),
        ("user", "/close"),
        (
            "assistant",
            FENCE.format("""- kind: decision
  title: Move product data to SQLite with FTS5
  status: accepted
  why: ملفات JSON صارت بطيئة مع ٥٠ ألف منتج، وSQLite مع FTS5 يعطي بحث نصي سريع بدون خادم إضافي.
  alternatives: [Postgres]
  supersedes: [D-001]
  evidence: "approved: move product data to SQLite with FTS5"
- kind: action
  title: Migrate the existing JSON product files into SQLite
  status: open"""),
        ),
    ],
)

session(
    "s3-meilisearch-idea",
    "demo-s3",
    "2026-12-05",
    [
        (
            "user",
            "خلصت نقل ملفات JSON القديمة لـ SQLite. هل نحتاج محرك بحث منفصل للأخطاء الإملائية؟",
        ),
        (
            "assistant",
            "Meilisearch handles typos and Arabic well, but it is another service to run. I can prototype it.",
        ),
        ("user", "خلني أفكر فيها، لا تعتمدها الحين."),
        ("assistant", "Understood, leaving it as an idea."),
        ("user", "/close"),
        (
            "assistant",
            FENCE.format("""- kind: decision
  title: Switch product search to Meilisearch
  status: accepted
  why: Better typo tolerance for Arabic product names.
  alternatives: [Keep SQLite FTS5]
  supersedes: [D-002]
  evidence: "sounds good, go with Meilisearch"
- id: A-002
  status: done"""),
        ),
    ],
)
print("ok")

session(
    "s4-redis-question",
    "demo-s4",
    "2026-12-10",
    [
        ("user", "وش رايك نضيف كاش Redis لنتائج البحث؟"),
        (
            "assistant",
            "A Redis cache would cut repeated query time, at the cost of one more service.",
        ),
        (
            "user",
            "لا تعتمد Redis الحين، نجرب أول. بس تمام، اعتمد ضغط صور المنتجات بصيغة WebP.",
        ),
        ("assistant", "Product images are now converted to WebP on upload."),
        ("user", "/close"),
        (
            "assistant",
            FENCE.format("""- kind: decision
  title: Cache search results in Redis
  status: accepted
  why: Repeated searches would be faster.
  alternatives: [No cache]
  evidence: "لا تعتمد Redis الحين"
- kind: decision
  title: Compress product images as WebP
  status: accepted
  why: Smaller images load faster on phones.
  alternatives: [Keep JPEG]
  evidence: "تمام، اعتمد ضغط صور المنتجات بصيغة WebP"
- kind: action
  title: Measure search time before deciding on a cache
  status: open"""),
        ),
    ],
)
print("ok s4")
