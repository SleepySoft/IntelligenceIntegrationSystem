"""仅记录 Hub 确认接收的正文长度，不保存文章、网址或凭据。"""
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from GlobalConfig import DATA_PATH

DB_PATH = Path(DATA_PATH) / "source_cleaning.db"


def record_cleaning(domain_name, source, uuid, outcome, before, after):
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH, timeout=1)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS articles (
            domain_name TEXT NOT NULL, uuid TEXT NOT NULL, source TEXT NOT NULL,
            accepted_at INTEGER NOT NULL, outcome TEXT NOT NULL,
            before_chars INTEGER NOT NULL, after_chars INTEGER NOT NULL,
            PRIMARY KEY (domain_name, uuid)
        ) WITHOUT ROWID""")
        db.execute("""INSERT INTO articles
            (domain_name, uuid, source, accepted_at, outcome, before_chars, after_chars)
            VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(domain_name, uuid) DO NOTHING""",
                   (domain_name, uuid, source, int(time.time()), outcome, before, after))


def summarize(start, end, *, domain=None, source=None, daily=False, matched_only=False):
    """按本地自然日、领域和来源聚合。比例使用字符总数加权。"""
    if not DB_PATH.exists():
        return []
    day = "date(accepted_at, 'unixepoch', 'localtime')" if daily else "''"
    match = "outcome IN ('cleaned','unchanged','fallback')"
    with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute(f"""
            SELECT {day} AS day, domain_name, source, count(*) AS articles,
                   sum({match}) AS matched,
                   sum(outcome = 'cleaned') AS cleaned, sum(outcome = 'fallback') AS fallback,
                   sum(before_chars) AS original, sum(after_chars) AS kept,
                   sum(before_chars - after_chars) AS removed
            FROM articles WHERE accepted_at >= ? AND accepted_at < ?
              AND (? IS NULL OR domain_name = ?) AND (? IS NULL OR source = ?)
              AND (NOT ? OR {match})
            GROUP BY day, domain_name, source ORDER BY day, removed DESC, domain_name, source
        """, (start, end, domain, domain, source, source, matched_only)).fetchall()
