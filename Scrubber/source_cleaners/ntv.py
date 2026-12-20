"""清理模式：精确删除独立播放器状态和复制视频网址菜单，保留视频标题、地震表格及报道。"""

_CONTROLS = {
    "Video Player is loading.",
    "This is a modal window.",
    "No compatible source was found for this media.",
    "- Geçerli zamana ait video URL'sini kopyala",
}


def clean(text: str) -> str:
    if "This is a modal window." not in text or "video URL'sini kopyala" not in text:
        return text
    return "\n\n".join(p for p in text.split("\n\n") if p.strip() not in _CONTROLS)
