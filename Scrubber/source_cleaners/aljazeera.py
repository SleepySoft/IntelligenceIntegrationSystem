"""分享栏和正文中间的推荐卡片都有明确的结束标记。"""
import re


def clean(text: str) -> str:
    text = re.sub(
        r"(?ms)^share-nodes\n\nShare\n\n\[facebook\]\(https://www\.facebook\.com/sharer/"
        r"[^\n]*(?:\n[^\n]+)*?\n\ngoogleAdd Al Jazeera on Googleinfo(?=\n|$)", "", text)
    return re.sub(
        r"(?m)^## Recommended Stories\n\nlist of \d+ items\n\n"
        r"(?: +\* list \d+ of \d+\[[^\n]+(?:\n[^\n]+)*\n\n)+end of list(?=\n|$)",
        "", text)
