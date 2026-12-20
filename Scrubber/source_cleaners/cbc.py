"""清理模式：删除播放器时长控件与纯站内链接的篇末推荐列表，保留视频说明、日期和后续新闻。"""
import re


def clean(text: str) -> str:
    text = re.sub(r"(?m)^Duration\n\n(?:closed caption\n\n)?\d{1,3}:\d{2}(?::\d{2})?(?:\n\n|\Z)", "", text)
    body, marker, links = text.rpartition("\n**MORE TOP STORIES**\n\n")
    if marker and re.fullmatch(r"(?: +\* \[[^\n]+\]\(/news/[^\s)]+\)(?:\n|\Z)){2,}", links):
        return body.rstrip()
    return text
