"""清理模式：仅删除独立成段的两种合作媒体推广。保留持续更新提示、供稿署名和后续正文。"""

_PROMOS = {
    "*See more Israeli sports coverage at www.sportsrabbi.com/en*",
    "For more stories from The Media Line go to [themedialine.org](https://themedialine.org/)",
}


def clean(text: str) -> str:
    return "\n\n".join(p for p in text.split("\n\n") if p.strip() not in _PROMOS)
