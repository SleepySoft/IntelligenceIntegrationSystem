"""行业 v2 文字容差。默认只读分析统计；--replay 复用保留的会话，不调用模型。"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace

import json_repair

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from GlobalConfig import DATA_PATH
from IntelligenceDomains.industry import create_domain
from IntelligenceDomains.industry.storage import IndustryArchivedDataV4
from ServiceComponent.analysis_messages import extract_pure_response, extract_pure_json_text


def read_attempts(directory, start, end, *, domain='industry', version=2):
    uri = (directory / "analysis_stats.db").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        db.row_factory = sqlite3.Row
        obs = (directory / "ai_client_observations.db").resolve().as_uri() + "?mode=ro"
        db.execute("ATTACH DATABASE ? AS obs", (obs,))
        db.execute("PRAGMA query_only=ON")
        # 先找每篇在库内的最早正式调用，剔除跨窗口持久化重试。
        return list(db.execute("""
            WITH first AS (
              SELECT uuid,min(id) first_id FROM attempts
              WHERE domain_name=:domain AND shadow=0 GROUP BY uuid
            )
            SELECT a.id, a.uuid, a.ai_model, a.request_id, a.error_class, a.validation_fingerprint,
                   f.first_id, o.reported_total_tokens tokens, o.reported_output_tokens out_tokens
            FROM first f JOIN attempts b ON f.first_id=b.id
            JOIN attempts a ON a.uuid=f.uuid AND a.shadow=0 AND a.domain_name=:domain
            LEFT JOIN obs.ai_calls o ON a.request_id=o.request_id
            WHERE b.ts>=:start AND b.ts<:end AND b.attempt_no=1 AND b.prompt_version=:version
              AND a.ts<:end AND a.prompt_version=:version ORDER BY a.id
        """, dict(start=start, end=end, domain=domain, version=version)))


def responses(directory, requests, start, end, *, version=2):
    # 会话文件名是本地时间；以 request_id 为准，忽略过期或找不到的文件。
    first = (start.astimezone() - timedelta(days=1)).strftime("%Y%m%d")
    last = end.astimezone().strftime("%Y%m%d")
    for path in directory.glob("analysis_*.txt"):
        if not first <= path.name[9:17] <= last:
            continue
        try:
            with path.open(encoding="utf-8") as stream:
                stream.readline()
                meta = json.loads(stream.readline())
                rid = (meta.get("client_meta") or {}).get("request_id")
                if rid not in requests or meta.get("prompt_version") != version:
                    continue
                response = json.loads(stream.read().rsplit("\n[response]\n", 1)[1])
                text = response["choices"][0]["message"]["content"]
                text = extract_pure_json_text(extract_pure_response(text))
                try:
                    raw = json.loads(text)
                except json.JSONDecodeError:
                    raw = json_repair.loads(text)
        except (ValueError, TypeError, OSError, IndexError, KeyError, AttributeError):
            continue
        yield rid, raw


def replay(rows, directory, start, end):
    strict = create_domain().prompt_catalog.protocol_for(2).validate_result
    domain = create_domain(subsystem_config={"text_recovery": True})
    recover = domain.prompt_catalog.protocol_for(2).validate_result
    requests = {r["request_id"]: r for r in rows if r["id"] == r["first_id"] and r["request_id"]}
    counts, rules, saved = Counter(), Counter(), set()
    for rid, raw in responses(directory, requests, start, end):
        row = requests.pop(rid)
        counts["matched"] += 1
        try:
            original = strict(raw)
        except (ValueError, TypeError):
            original = None
        try:
            actual = recover(raw)
        except (ValueError, TypeError):
            if original is not None:
                raise RuntimeError("R1 rejected a previously accepted result")
            counts["rejected"] += 1
            continue
        if original is not None:
            if original.model_dump() != actual.model_dump():
                raise RuntimeError("R1 changed a previously accepted result")
            counts["strict_unchanged"] += 1
        else:
            saved.add(row["uuid"])
            counts["recovered"] += 1
            for field in actual._recovered_text_fields:
                if raw[field] != getattr(actual, field):
                    raise RuntimeError("unexpected truncation")
                rules[field] += 1
        # 只构造归档和派生事件，不注入存储端口。
        prepared = domain.storage.prepare(
            SimpleNamespace(name="industry"), {"title": "offline", "content": "offline"},
            actual, prompt_version=2, ai_service="offline", ai_model=row["ai_model"],
            intelligence_uuid=row["uuid"], informant="https://example.invalid/offline",
            total_score=None, quality=None)
        payload = prepared.archive_payload
        archive = payload if prepared.low_value else payload.archive
        IndustryArchivedDataV4.model_validate(archive.model_dump(mode="json"))
        counts["archive_roundtrip"] += 1
    later = [r for r in rows if r["uuid"] in saved and r["id"] != r["first_id"]]
    return dict(counts, fields=rules, later_attempts=len(later),
                later_usage_known=sum(r["tokens"] is not None for r in later),
                later_tokens=sum(r["tokens"] or 0 for r in later),
                later_output_tokens=sum(r["out_tokens"] or 0 for r in later))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=datetime.fromisoformat, required=True)
    parser.add_argument("--until", type=datetime.fromisoformat, default=datetime.now(timezone.utc))
    parser.add_argument("--data", type=Path, default=Path(DATA_PATH))
    parser.add_argument("--conversation", type=Path, default=ROOT / "conversation" / "analysis")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    start, end = [t.astimezone(timezone.utc) for t in (args.since, args.until)]
    if start >= end:
        parser.error("since must precede until")
    rows = read_attempts(args.data, start.isoformat(), end.isoformat())
    first = [r for r in rows if r["first_id"] == r["id"]]
    passed = [r for r in first if r["error_class"] is None]
    tags = Counter(r["validation_fingerprint"] for r in passed
                   if (r["validation_fingerprint"] or "").startswith("text_r1:"))
    result = dict(start=start.isoformat(), end=end.isoformat(), items=len(first),
                  strict_pass=len(passed)-sum(tags.values()), usable_first=len(passed),
                  recovered_first=sum(tags.values()), recovered_fields=tags,
                  attempts=len(rows), usage_known=sum(r["tokens"] is not None for r in rows),
                  tokens=sum(r["tokens"] or 0 for r in rows))
    if args.replay:
        result["offline"] = replay(rows, args.conversation, start, end)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
