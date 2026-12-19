"""按本机自然日查看已接收文章的正文清理效果。"""
import argparse
import sys
from itertools import groupby
from datetime import date, datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Scrubber.source_cleaners.stats import summarize


def render(rows):
    fields = ("articles", "matched", "cleaned", "fallback", "original", "kept", "removed")
    print("日期\t领域\t来源\t接收篇数\t匹配插件\t缩短篇数\t回退篇数\t原字符\t保留字符\t删除字符\t删除比例")

    def line(day, domain, source, row):
        ratio = row["removed"] / row["original"] if row["original"] else 0
        print(day or "-", domain, source, *(row[k] for k in fields), f"{ratio:.2%}", sep="\t")

    def total(items):
        return {k: sum(r[k] for r in items) for k in fields}

    for day, group in groupby(rows, key=lambda row: row["day"]):
        items = list(group)
        for row in items:
            line(day, row["domain_name"], row["source"], row)
        if day:
            line(day, "-", "当日合计", total(items))
    if rows:
        line("-", "-", "合计", total(rows))
    else:
        print("该时间范围尚无接收记录")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="包含结束日在内的天数")
    parser.add_argument("--end", type=date.fromisoformat, default=date.today(), help="YYYY-MM-DD")
    parser.add_argument("--domain")
    parser.add_argument("--source")
    parser.add_argument("--daily", action="store_true")
    parser.add_argument("--matched-only", action="store_true", help="仅统计匹配清理插件的文章")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days 必须为正整数")
    end = args.end + timedelta(days=1)
    start = end - timedelta(days=args.days)
    print(f"{start} 至 {args.end}（本机日期，含首尾）")
    render(summarize(datetime.combine(start, time.min).timestamp(),
                     datetime.combine(end, time.min).timestamp(),
                     domain=args.domain, source=args.source, daily=args.daily, matched_only=args.matched_only))


if __name__ == "__main__":
    main()
