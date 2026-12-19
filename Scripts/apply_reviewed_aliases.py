"""按 QID 补录已复核名称。默认内存预演，--apply 备份后事务写入。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from EntityAliasV2.normalize import normalize_name
from EntityAliasV2.types import CANONICAL_TYPES

REVIEW = ROOT / "EntityAliasV2/reviewed_names.json"


def apply_reviews(conn, reviews):
    """不自动创建实体、覆盖人工核实类型或解除同类型歧义。"""
    now = datetime.now(timezone.utc).isoformat()
    changes = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in reviews:
            qid, kind = row["qid"], row["type"]
            if kind not in CANONICAL_TYPES:
                raise ValueError(kind)
            record = conn.execute("""
                SELECT e.id, e.canonical_type, e.status FROM entities e
                JOIN entity_refs r ON e.id=r.entity_id
                WHERE r.namespace='wikidata' AND r.value=?""", (qid,)).fetchone()
            if not record:
                continue
            uid, previous, status = record
            if previous != kind:
                if previous != row.get("previous_type") or status == "verified":
                    raise ValueError(f"{qid} 类型不符合复核前提")
                conn.execute("UPDATE entities SET canonical_type=?, updated_at=? WHERE id=?",
                             (kind, now, uid))
                changes.append((qid, previous, kind))
            for field, mode in (("direct", "direct"), ("context", "context_required")):
                for name in row.get(field, []):
                    key = normalize_name(name)
                    matches = conn.execute("""
                        SELECT n.entity_id,n.resolution,n.role FROM entity_names n
                        JOIN entities e ON e.id=n.entity_id
                        WHERE normalized_name=? AND canonical_type=?""", (key, kind)).fetchall()
                    if not key or any(m[0] != uid or m[2] == "metonym" for m in matches):
                        raise ValueError(f"{qid} 名称冲突 {name}")
                    if not matches:
                        conn.execute("""INSERT INTO entity_names
                            (entity_id,name,normalized_name,kind,resolution,created_at)
                            VALUES (?,?,?,'alias',?,?)""", (uid, name, key, mode, now))
                    elif matches[0][1] == "context_required" and mode == "direct":
                        conn.execute("""UPDATE entity_names SET resolution='direct'
                            WHERE entity_id=? AND normalized_name=?""", (uid, key))
                    else:
                        continue
                    conn.execute("UPDATE entities SET updated_at=? WHERE id=?", (now, uid))
                    changes.append((qid, name, mode))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    path = args.database.resolve(strict=True)
    reviews = json.loads(REVIEW.read_text(encoding="utf8"))
    source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    preview = sqlite3.connect(":memory:")
    source.backup(preview)
    changes = apply_reviews(preview, reviews)
    print("预演", changes)
    if args.apply and changes:
        backup = path.with_suffix(f".{datetime.now():%Y%m%d%H%M%S%f}.bak")
        with backup.open("xb"):
            pass
        backup.chmod(0o600)
        source.backup(sqlite3.connect(backup))
        print("备份", backup)
        print("已写入", apply_reviews(sqlite3.connect(path), reviews))


if __name__ == "__main__":
    main()
