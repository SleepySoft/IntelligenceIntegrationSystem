"""跨进程共享的每日影子配额。只在开启上限时使用，异常时放弃本次影子。"""
import sqlite3
from datetime import date
from pathlib import Path

from GlobalConfig import DATA_PATH


def reserve_shadow(domain, experiment, uid, limit):
    if not uid or limit <= 0:
        return False
    db = sqlite3.connect(Path(DATA_PATH) / "shadow_budget.db", timeout=1)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS reservations (
                day TEXT, domain TEXT, experiment TEXT, uid TEXT,
                PRIMARY KEY(day, domain, experiment, uid))""")
            db.execute("BEGIN IMMEDIATE")
            key = (date.today().isoformat(), domain, experiment)
            count = db.execute("""SELECT count(*) FROM reservations
                WHERE day=? AND domain=? AND experiment=?""", key).fetchone()[0]
            if count >= limit:
                return False
            return db.execute("INSERT OR IGNORE INTO reservations VALUES (?,?,?,?)",
                              (*key, uid)).rowcount == 1
    finally:
        db.close()
