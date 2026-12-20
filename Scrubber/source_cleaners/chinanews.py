"""清理模式：完整匹配四种播放器设置面板，另删工行贷款空广告链接及其表格分隔符。

未知播放器版本保留。正文、编辑署名和其他银行链接均保留。
"""
import re

_PANEL = (
    'Play Video\n'
    '\n'
    'Play\n'
    '\n'
    'Mute\n'
    '\n'
    'Current Time 0:00\n'
    '\n'
    '/\n'
    '\n'
    'Duration Time 0:00\n'
    '\n'
    'Loaded: 0%\n'
    '\n'
    'Progress: 0%\n'
    '\n'
    'Stream TypeLIVE\n'
    '\n'
    'Remaining Time -0:00\n'
    '\n'
    'Playback Rate\n'
    '\n'
    '1\n'
    '\n'
    '  * Chapters\n'
    '\n'
    'Chapters\n'
    '\n'
    '  * descriptions off, selected\n'
    '\n'
    'Descriptions\n'
    '\n'
    '  * subtitles off, selected\n'
    '\n'
    'Subtitles\n'
    '\n'
    '  * captions off, selected\n'
    '\n'
    'Captions\n'
    '\n'
    'Audio Track\n'
    '\n'
    'Fullscreen\n'
    '\n'
    'This is a modal window.\n'
    '\n'
    'Caption Settings Dialog\n'
    '\n'
    'Beginning of dialog window. Escape will cancel and close the window.\n'
    '\n'
    'TextColorWhiteBlackRedGreenBlueYellowMagentaCyanTransparencyOpaqueSemi-\n'
    'TransparentBackgroundColorBlackWhiteRedGreenBlueYellowMagentaCyanTransparencyOpaqueSemi-\n'
    'TransparentTransparentWindowColorBlackWhiteRedGreenBlueYellowMagentaCyanTransparencyTransp'
    'arentSemi-\n'
    'TransparentOpaque\n'
    '\n'
    'Font Size50%75%100%125%150%175%200%300%400%\n'
    '\n'
    'Text Edge StyleNoneRaisedDepressedUniformDropshadow\n'
    '\n'
    'Font FamilyProportional Sans-SerifMonospace Sans-SerifProportional\n'
    'SerifMonospace SerifCasualScriptSmall Caps\n'
    '\n'
    'DefaultsDone'
)
_CAPTIONS = "  * captions settings, opens captions settings dialog\n"
_ERROR = ("The media could not be loaded, either because the server or network failed or\n"
          "because the format is not supported.\n\n")
_PANELS = tuple(
    _PANEL.replace("  * captions off", captions + "  * captions off")
    .replace("Caption Settings Dialog", error + "Caption Settings Dialog")
    for captions in ("", _CAPTIONS) for error in ("", _ERROR)
)
_AD = re.compile(
    r"(?m)^\[\]\(https://corporbank-\n?simp\.icbc\.com\.cn/frame/web/index\.html"
    r"\?url=/ebankloanweb/protalpage/netLoanNewPage\.jsp&height=1310&headerIndex=0\)"
    r" *\n--- *\n *\n"
)


def clean(text: str) -> str:
    for panel in _PANELS:
        text = text.replace(panel + "\n\n", "")
    return _AD.sub("", text)
