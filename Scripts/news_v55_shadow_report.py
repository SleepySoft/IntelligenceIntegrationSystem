"""240 新闻 v55 只读统计。--replay 使用固定历史 v48 首答，不发模型请求。"""
import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from pymongo import MongoClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from GlobalConfig import DATA_PATH
from IntelligenceDomains.news import create_domain
from Scripts.industry_text_recovery_report import read_attempts, responses
from Scripts.industry_v9_shadow_report import metrics
from ServiceComponent.intelligence_contracts import (
    APPENDIX_AI_MODEL, APPENDIX_EXTRACTION_QUALITY, APPENDIX_FIELD, APPENDIX_PROMPT_VERSION,
)

EXP = "news-v48-v55-r1-20261218"
CAT = create_domain().prompt_catalog


def replay():
    start, end = map(datetime.fromisoformat, ("2026-12-17T03:11:44+00:00", "2026-12-18T03:15:48+00:00"))
    rows = read_attempts(Path(DATA_PATH), start.isoformat(), end.isoformat(), domain="news", version=48)
    req = {r["request_id"]: r for r in rows if r["id"] == r["first_id"] and r["request_id"]}
    counts = Counter()
    for rid, raw in responses(ROOT/"conversation/analysis", req, start, end, version=48):
        req.pop(rid)
        try:
            a = CAT.protocol_for(48).validate_result(raw)
        except (TypeError, ValueError):
            a = None
        try:
            b = CAT.protocol_for(55).validate_result(raw)
        except (TypeError, ValueError):
            if a is not None:
                raise RuntimeError("v55 rejected strict success")
            counts["failed"] += 1
            continue
        if a is not None:
            if a.model_dump() != b.model_dump():
                raise RuntimeError("v55 changed strict success")
            counts["strict"] += 1
        else:
            counts[b._recovery_tag] += 1
    return dict(counts, missing=len(req))


def summarize(rows):
    passed = [r for r in rows if not r["error_class"]]
    recovered = Counter(r["validation_fingerprint"] for r in passed
                        if (r["validation_fingerprint"] or "").startswith("news_r1:"))
    return dict(items=len(rows), strict=len(passed)-sum(recovered.values()), recovered=recovered,
                usable=len(passed), errors=Counter(r["error_class"] for r in rows if r["error_class"]),
                tokens=sum(r["tokens"] or 0 for r in rows),
                usage_known=sum(r["tokens"] is not None for r in rows))


def report(db):
    path = Path(DATA_PATH).resolve()
    with sqlite3.connect((path/"analysis_stats.db").as_uri()+"?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("ATTACH DATABASE ? AS obs", ((path/"ai_client_observations.db").as_uri()+"?mode=ro",))
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute("""
            SELECT a.*, o.reported_total_tokens tokens FROM attempts a
            LEFT JOIN obs.ai_calls o USING(request_id)
            WHERE a.domain_name='news' AND a.uuid IN (
                SELECT uuid FROM attempts WHERE domain_name='news' AND shadow=1
                    AND prompt_version=55 AND experiment_id=?
            ) AND ((shadow=0 AND prompt_version=48) OR (shadow=1 AND experiment_id=? AND prompt_version=55))
            ORDER BY a.id
        """, (EXP, EXP)).fetchall()
    first = {48: {}, 55: {}}
    for r in rows:
        first[r["prompt_version"]].setdefault(r["uuid"], r)
    pairs = [u for u, s in first[55].items() if u in first[48]
             and all(s[k] and first[48][u][k] == s[k] for k in ("ai_model", "client_name"))]
    query = dict(domain_name="news", experiment_id=EXP, primary_prompt_version=48,
                 shadow_prompt_version=55, source_uuid={"$in": list(first[55])},
                 primary_prompt_sha256=hashlib.sha256(CAT.text_for(48).encode()).hexdigest(),
                 shadow_prompt_sha256=hashlib.sha256(CAT.text_for(55).encode()).hexdigest())
    routes, totals, seen = Counter(), {48: Counter(), 55: Counter()}, set()
    review = []
    for s in db.analysis_shadow.find(query):
        uid = s["source_uuid"]
        if (uid in seen or s["ai_model"] != s["primary_ai_model"]
                or s["primary_client_name"] != s["shadow_client_name"]):
            continue
        p = db.intelligence_v4_archived.find_one({"UUID": uid}) or db.intelligence_v4_low_value.find_one({"UUID": uid})
        meta = (p or {}).get(APPENDIX_FIELD, {})
        if meta.get(APPENDIX_AI_MODEL) != s["ai_model"] or meta.get(APPENDIX_PROMPT_VERSION) != 48:
            continue
        seen.add(uid)
        a = s["analysis"]
        routes[p["TAXONOMY"]+" → "+a["TAXONOMY"]] += 1
        if p["TAXONOMY"] != a["TAXONOMY"]:
            review.append(uid)
        if "NonIntelligence" not in (p["TAXONOMY"], a["TAXONOMY"]):
            left = metrics(p, meta.get(APPENDIX_EXTRACTION_QUALITY))
            right = metrics(a, s.get("extraction_quality"))
            totals[48].update(left)
            totals[55].update(right)
            if right["events"] < left["events"] or right["predicate_hits"] < right["predicates"]:
                review.append(uid)
    return dict(experiment=EXP, all_shadow=summarize(list(first[55].values())),
                paired_first={v: summarize([first[v][u] for u in pairs]) for v in first},
                matched_archives=len(seen), routes=routes, valuable_totals=totals, review=sorted(set(review)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true")
    if parser.parse_args().replay:
        result = replay()
    else:
        with MongoClient("localhost", serverSelectionTimeoutMS=3000) as client:
            result = report(client.IntelligenceIntegrationSystem)
    print(json.dumps(result, ensure_ascii=False, indent=2))
