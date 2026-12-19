"""只移除带多条时间戳的文末推荐列表。"""
import re


def clean(text: str) -> str:
    body, marker, tail = text.rpartition("\n## あわせて読みたい\n")
    if marker and len(re.findall(r"(?m)^\d+月\d+日 \d+:\d{2}$", tail)) >= 2:
        if re.search(r"\d+月\d+日 \d+:\d{2}\s*\Z", tail):
            return body.rstrip()
    return text
