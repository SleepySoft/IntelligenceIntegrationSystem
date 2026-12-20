"""清理模式：逐个匹配 DW 分享按钮，另删独立广告标签、Google 推广、播放器提示和反馈页脚。

分享按钮要求空链接文本、DW 分享参数和对应的界面标签。保留短链接、图片说明和直播时间线。
"""
import re

_BUTTON = re.compile(
    r'\[\]\([^"\s]{1,1500}(?:\n[^"\s]{1,1500}){0,3}[ \n]'
    r'"External[ \n]link[ \n]—[ \n]share[ \n]this[ \n]page[ \n]with[ \n]'
    r'(?:Facebook(?:[ \n]messenger)?|X / Twitter|Reddit|EMail|Whatsapp|Telegram|Linkedin|SMS)"\)'
)
_GOOGLE = ('[Prefer DW on Google](https://www.google.com/preferences/source?q=dw.com\n'
           '"External link — Prefer DW on Google")')
_VIDEO = ('To view this video please enable JavaScript, and consider upgrading to a web\n'
          'browser that [supports HTML5 video](https://videojs.com/html5-video-support/)')


def clean(text: str) -> str:
    def remove_button(match):
        button = match.group()
        return "" if "p.dw.com/p/" in button and "SharingButton" in button else button

    result = _BUTTON.sub(remove_button, text)
    if result != text:
        result = result.replace("\n\nAdvertisement\n\n", "\n\n")
    result = result.replace(_GOOGLE, "").replace(_VIDEO, "")
    result = re.sub(r"\n+Send us your feedback\n\n## Your feedback\s*\Z", "", result)
    return re.sub(r"\n{3,}", "\n\n", result).strip() if result != text else text
