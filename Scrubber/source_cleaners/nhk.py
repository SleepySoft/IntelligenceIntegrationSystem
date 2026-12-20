"""清理模式：仅当篇末推荐区有至少两个日期时间且以时间结尾时删除，保留前面的报道。"""
import re


def clean(text: str) -> str:
    body, marker, tail = text.rpartition("\n## あわせて読みたい\n")
    if marker and len(re.findall(r"(?m)^\d+月\d+日 \d+:\d{2}$", tail)) >= 2:
        if re.search(r"\d+月\d+日 \d+:\d{2}\s*\Z", tail):
            return body.rstrip()
    return text
