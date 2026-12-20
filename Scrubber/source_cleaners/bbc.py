"""清理模式：只删除 Related topics 标题及紧随的站内 /news/ 链接列表，保留后续正文。"""
import re


def clean(text: str) -> str:
    return re.sub(r"(?m)^## Related topics\n\n(?: +\* \[[^\n]+?\]\(/news/[^\s)]+\)(?:\n|$))+",
                  "", text).rstrip() if "## Related topics" in text else text
