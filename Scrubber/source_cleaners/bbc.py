"""仅匹配由站内链接组成的 Related topics 区块。"""
import re


def clean(text: str) -> str:
    return re.sub(r"(?m)^## Related topics\n\n(?: +\* \[[^\n]+?\]\(/news/[^\s)]+\)(?:\n|$))+",
                  "", text).rstrip() if "## Related topics" in text else text
