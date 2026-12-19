"""按 QID 或本地复核键补录已复核名称。默认内存预演，--apply 备份后事务写入。"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from EntityAliasV2.normalize import normalize_name
from EntityAliasV2.types import CANONICAL_TYPES

REVIEW = ROOT / "EntityAliasV2/reviewed_names.json"


def apply_reviews(conn, reviews):
    """仅显式提供 canonical 时建档。类型冲突和同类型歧义整批回滚。"""
    now = datetime.now(timezone.utc).isoformat()
    changes = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in reviews:
            kind = row["type"]
            external = bool(row.get("qid"))
            identifier = str(row.get("qid") or row.get("local_key") or "").strip()
            if (kind not in CANONICAL_TYPES or not identifier
                    or (external and ("local_key" in row or not re.fullmatch(r"Q[1-9][0-9]*", identifier)))):
                raise ValueError(f"非法复核键或类型 {identifier} {kind}")
            namespace = "wikidata" if external else "iis_review"
            record = conn.execute("""
                SELECT e.id, e.canonical_type, e.status FROM entities e
                JOIN entity_refs r ON e.id=r.entity_id
                WHERE r.namespace=? AND r.value=?""", (namespace, identifier)).fetchone()
            canonical = str(row.get("canonical") or "").strip()
            for field in ("direct", "context"):
                values = row.get(field, [])
                if not isinstance(values, list) or any(not isinstance(n, str) for n in values):
                    raise ValueError(f"{identifier} {field} 必须是名称数组")
            if not external and not canonical:
                raise ValueError("本地复核键必须声明 canonical")
            if not record:
                if not canonical:
                    continue
                uid = "ent2_" + uuid.uuid4().hex[:16]
                conn.execute("""INSERT INTO entities
                    (id,canonical_type,status,created_at,updated_at)
                    VALUES (?,?,'verified',?,?)""", (uid, kind, now, now))
                conn.execute("INSERT INTO entity_refs(entity_id,namespace,value) VALUES (?,?,?)",
                             (uid, namespace, identifier))
                record = (uid, kind, "verified")
                changes.append((identifier, "create", canonical))
            uid, previous, status = record
            if previous != kind:
                if previous != row.get("previous_type") or status == "verified":
                    raise ValueError(f"{identifier} 类型不符合复核前提")
                conn.execute("UPDATE entities SET canonical_type=?, updated_at=? WHERE id=?",
                             (kind, now, uid))
                changes.append((identifier, previous, kind))
            for mode, names in (("direct", ([canonical] if canonical else []) + row.get("direct", [])),
                                ("context_required", row.get("context", []))):
                for name in names:
                    key = normalize_name(name)
                    matches = conn.execute("""
                        SELECT n.entity_id,n.resolution,n.role FROM entity_names n
                        JOIN entities e ON e.id=n.entity_id
                        WHERE normalized_name=? AND canonical_type=?""", (key, kind)).fetchall()
                    if not key or any(m[0] != uid or m[2] == "metonym" for m in matches):
                        raise ValueError(f"{identifier} 名称冲突 {name}")
                    if not matches:
                        kind_name = "alias"
                        if name == canonical and not conn.execute(
                                "SELECT 1 FROM entity_names WHERE entity_id=? AND kind='canonical'",
                                (uid,)).fetchone():
                            kind_name = "canonical"
                        conn.execute("""INSERT INTO entity_names
                            (entity_id,name,normalized_name,kind,resolution,created_at)
                            VALUES (?,?,?,?,?,?)""", (uid, name, key, kind_name, mode, now))
                    elif matches[0][1] == "context_required" and mode == "direct":
                        conn.execute("""UPDATE entity_names SET resolution='direct'
                            WHERE entity_id=? AND normalized_name=?""", (uid, key))
                    else:
                        continue
                    conn.execute("UPDATE entities SET updated_at=? WHERE id=?", (now, uid))
                    changes.append((identifier, name, mode))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    path = args.database.resolve(strict=True)
    reviews = json.loads(REVIEW.read_text(encoding="utf8"))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(":memory:")) as preview:
            source.backup(preview)
            changes = apply_reviews(preview, reviews)
        print("预演", changes)
        if not args.apply or not changes:
            return
        backup = path.with_suffix(f".{datetime.now():%Y%m%d%H%M%S%f}.bak")
        with backup.open("xb"):
            pass
        backup.chmod(0o600)
        with closing(sqlite3.connect(backup)) as copy:
            source.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("备份校验失败")
        print("备份", backup)
        with closing(sqlite3.connect(path)) as live:
            live.execute("PRAGMA foreign_keys=ON")
            print("已写入", apply_reviews(live, reviews))


if __name__ == "__main__":
    main()
