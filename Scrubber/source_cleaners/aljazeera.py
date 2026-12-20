"""清理模式：按分享栏首尾标记及带编号、结束标记的 Recommended Stories 列表删除组件，保留后续段落。"""
import re


def clean(text: str) -> str:
    text = re.sub(
        r"(?ms)^share-nodes\n\nShare\n\n\[facebook\]\(https://www\.facebook\.com/sharer/"
        r"[^\n]*(?:\n[^\n]+)*?\n\ngoogleAdd Al Jazeera on Googleinfo(?=\n|$)", "", text)
    return re.sub(
        r"(?m)^## Recommended Stories\n\nlist of \d+ items\n\n"
        r"(?: +\* list \d+ of \d+\[[^\n]+(?:\n[^\n]+)*\n\n)+end of list(?=\n|$)",
        "", text)
