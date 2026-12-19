"""240 行业 Shadow 只读报告。统计全部候选尝试，成功配对按版本和模型核对。"""
import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from pymongo import MongoClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from IntelligenceDomains.industry import create_domain
from ServiceComponent.intelligence_contracts import (
    APPENDIX_AI_MODEL, APPENDIX_EXTRACTION_QUALITY, APPENDIX_FIELD, APPENDIX_PROMPT_VERSION,
)


def metrics(doc, quality):
    fields = ["EVENT_BRIEF", "REASON", "IMPACT", "TIPS", "EVENT_TEXT"]
    seen, repeated, chars = set(), 0, 0
    for key in fields:
        text = "".join((doc.get(key) or "").split())
        chars += len(text)
        grams = {text[i:i+8] for i in range(len(text)-7)}
        repeated += len(grams & seen)
        seen |= grams
    event_count = len((doc.get("EVENT_EXTRACTION") or {}).get("events", []))
    counts = Counter(chars=chars, repeated_8grams=repeated, events=event_count)
    if quality:
        pred = quality["surface_grounding"]["predicate"]
        counts.update(quality_known=1, predicate_hits=pred["hit"], predicates=pred["total"],
                      role_conflicts=quality["role_type_conflict_count"],
                      unknown_roles=quality["unregistered_role_count"])
    return counts


CURRENT = ("industry-v9-v2-r1-20261219", 2, 9)
PREVIOUS = ("industry-v2-v9-r1-20261217", 9, 2)


def attempts(exp, version, primary):
    with sqlite3.connect((ROOT / "_data/analysis_stats.db").as_uri()+"?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS obs", (
            (ROOT / "_data/ai_client_observations.db").as_uri()+"?mode=ro",))
        db.execute("PRAGMA query_only=ON")
        return list(db.execute("""
            WITH candidates AS (
                SELECT DISTINCT uuid FROM attempts WHERE domain_name='industry'
                  AND shadow=1 AND experiment_id=? AND prompt_version=?
            )
            SELECT a.*, o.reported_total_tokens tokens, o.reported_output_tokens output
            FROM attempts a JOIN candidates USING(uuid)
            LEFT JOIN obs.ai_calls o USING(request_id)
            WHERE a.domain_name='industry' AND ((shadow=0 AND prompt_version=?)
                OR (shadow=1 AND experiment_id=? AND prompt_version=?)) ORDER BY a.id
        """, (exp, version, primary, exp, version)))


def summarize(rows):
    first = {}
    for row in rows:
        first.setdefault(row["uuid"], row)
    good = [r for r in first.values() if r["error_class"] is None]
    return dict(items=len(first), calls=len(rows), first_usable=len(good),
                first_strict=sum(not (r["validation_fingerprint"] or "").startswith("text_r1:")
                                 for r in good),
                first_errors=Counter(r["error_class"] for r in first.values() if r["error_class"]),
                usage_known=sum(r["tokens"] is not None for r in rows),
                tokens=sum(r["tokens"] or 0 for r in rows),
                output=sum(r["output"] or 0 for r in rows))


def report(db, exp=CURRENT[0], version=CURRENT[1], primary=CURRENT[2]):
    cat = create_domain().prompt_catalog
    def digest(v):
        return hashlib.sha256(cat.text_for(v).encode()).hexdigest()
    rows = attempts(exp, version, primary)
    stats = {v: summarize([r for r in rows if r["prompt_version"] == v]) for v in (primary, version)}
    query = dict(domain_name="industry", experiment_id=exp, primary_prompt_version=primary,
                 shadow_prompt_version=version, primary_prompt_sha256=digest(primary),
                 shadow_prompt_sha256=digest(version))
    ids = {r["uuid"] for r in rows}
    pairs, review, totals = set(), {}, [Counter(), Counter()]
    routes = Counter()
    for s in db.analysis_shadow.find(query):
        uid = s["source_uuid"]
        if (uid not in ids or uid in pairs or not s["ai_model"]
                or s["ai_model"] != s["primary_ai_model"]
                or s["primary_client_name"] != s["shadow_client_name"]):
            continue
        p = db.industry_intelligence_v4_archived.find_one({"UUID": uid})
        if p is None:
            p = db.industry_intelligence_v4_low_value.find_one({"UUID": uid})
        meta = (p or {}).get(APPENDIX_FIELD, {})
        if meta.get(APPENDIX_AI_MODEL) != s["ai_model"] or meta.get(APPENDIX_PROMPT_VERSION) != primary:
            continue
        pairs.add(uid)
        a = s["analysis"]
        routes[p["TAXONOMY"]+" → "+a["TAXONOMY"]] += 1
        if p["TAXONOMY"] != a["TAXONOMY"]:
            review[uid] = "分流改变"
        elif p["TAXONOMY"] == "行业情报":
            left = metrics(p, meta.get(APPENDIX_EXTRACTION_QUALITY))
            right = metrics(a, s.get("extraction_quality"))
            totals[0].update(left)
            totals[1].update(right)
            if (right["events"] < left["events"] or right["role_conflicts"]
                    or right["predicate_hits"] < right["predicates"] or right["unknown_roles"]):
                review[uid] = "事件减少或证据、角色待核"
    return dict(experiment=exp, attempts=stats, matched=len(pairs),
                unmatched=len(ids-pairs), routes=routes, valuable_pair_totals=dict(zip((primary, version), totals)),
                review=review)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", action="store_true", help="查看切换前的 v2 → v9 实验")
    args = parser.parse_args()
    with MongoClient("localhost", serverSelectionTimeoutMS=3000) as client:
        print(json.dumps(report(client.IntelligenceIntegrationSystem, *(PREVIOUS if args.previous else CURRENT)), ensure_ascii=False, indent=2))
