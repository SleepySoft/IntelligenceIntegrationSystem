"""只读回放采集正文。按主机统计插件效果和跨文章重复行，不提交、不改库。"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from importlib import import_module
import logging
from pathlib import Path
import sys
from urllib.parse import urlsplit

from bson import ObjectId
from pymongo import MongoClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Scrubber.source_cleaners import PLUGINS, clean_content


def review(rows, measure, host=None, patterns=0):
    sources = {h: name for name, hosts in PLUGINS.items() for h in hosts}
    totals = defaultdict(Counter)
    lines = defaultdict(Counter)
    for row in rows:
        url = row.get("informant")
        text = row.get("content")
        if not isinstance(text, str) or not isinstance(url, str):
            continue
        try:
            hostname = urlsplit(url).hostname
        except ValueError:
            continue
        if not hostname or (host and hostname != host):
            continue
        source = sources.get(hostname)
        if not source and not host:
            continue
        cleaned = clean_content(source, url, text, logging) if source else text
        stats = totals[hostname]
        stats["articles"] += 1
        stats["changed"] += int(cleaned != text)
        stats["before"] += measure(text)
        stats["after"] += measure(cleaned)
        if patterns:
            lines[hostname].update({line.strip() for line in text.splitlines()
                                    if 4 <= len(line.strip()) <= 160})
    for name in sorted(totals):
        stats = totals[name]
        before = stats["before"]
        saved = before - stats["after"]
        print(f"{name} {stats['changed']}/{stats['articles']} {before} -> {stats['after']} "
              f"saved={saved} ({saved / max(1, before):.1%})")
        for line, n in lines[name].most_common(patterns):
            if n >= 3:
                print(f"  {n:5}  {ascii(line) if not line.isprintable() else line}")
    return totals


def parse_time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise argparse.ArgumentTypeError("时间必须包含时区")
    return stamp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="IntelligenceIntegrationSystem")
    parser.add_argument("--collection", default="intelligence_cached")
    parser.add_argument("--host", help="精确新闻主机名，可分析尚未注册的来源")
    parser.add_argument("--patterns", type=int, default=0, help="显示最常见的 N 个重复行")
    parser.add_argument("--since", type=parse_time)
    parser.add_argument("--until", type=parse_time, default=datetime.now(timezone.utc))
    parser.add_argument("--tokens", action="store_true", help="使用可选 tiktoken cl100k_base 估算")
    parser.add_argument("--list-plugins", action="store_true", help="列出任务、主机、脚本及清理模式，不连接数据库")
    args = parser.parse_args()
    if args.list_plugins:
        for name, hosts in sorted(PLUGINS.items()):
            plugin = import_module(f"Scrubber.source_cleaners.{name}")
            print(f"{name}  {', '.join(hosts)}  Scrubber/source_cleaners/{name}.py")
            print("  " + " ".join((plugin.__doc__ or "").split()))
        return
    start = args.since or args.until - timedelta(days=7)
    if start >= args.until or args.patterns < 0:
        parser.error("请检查时间窗口或重复行数量")
    measure = len
    if args.tokens:
        import tiktoken
        encoder = tiktoken.get_encoding("cl100k_base")

        def measure(text):
            return len(encoder.encode_ordinary(text))

    print("cl100k_base" if args.tokens else "characters", start, args.until)
    with MongoClient(serverSelectionTimeoutMS=5000) as client:
        query = {"_id": {"$gte": ObjectId.from_datetime(start),
                         "$lt": ObjectId.from_datetime(args.until)}}
        rows = client[args.database][args.collection].find(query, {"_id": 0, "informant": 1, "content": 1})
        review(rows, measure, args.host, args.patterns)


if __name__ == "__main__":
    main()
