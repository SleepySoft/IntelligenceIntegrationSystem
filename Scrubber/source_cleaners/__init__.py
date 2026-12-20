"""提交前按采集任务和精确主机名选择本地插件。插件只接收正文。"""
from importlib import import_module
from typing import NamedTuple
from urllib.parse import urlsplit


# 显式注册，不能用远端 URL 或采集参数拼接任意模块路径。
PLUGINS = {
    "abc": ("www.abc.net.au",),
    "aljazeera": ("www.aljazeera.com",),
    "bbc": ("www.bbc.co.uk", "www.bbc.com"),
    "cbc": ("www.cbc.ca",),
    "chinanews": ("www.chinanews.com.cn",),
    "dw": ("www.dw.com",),
    "elpais": ("elpais.com", "cincodias.elpais.com"),
    "france24": ("www.france24.com",),
    "guardian": ("www.theguardian.com",),
    "jpost": ("www.jpost.com",),
    "nhk": ("news.web.nhk",),
    "ntv": ("www.ntv.com.tr",),
    "rfi": ("www.rfi.fr",),
}


class CleaningResult(NamedTuple):
    text: str
    outcome: str


def clean_content(source: str, url: str, text: str, logger) -> str:
    return clean_with_outcome(source, url, text, logger).text


def clean_with_outcome(source: str, url: str, text: str, logger) -> CleaningResult:
    hosts = PLUGINS.get(source)
    if not hosts:
        return CleaningResult(text, "unconfigured")
    try:
        if urlsplit(url).hostname not in hosts:
            return CleaningResult(text, "host_mismatch")
        candidate = import_module(f"{__name__}.{source}").clean(text)
        if candidate == text:
            return CleaningResult(text, "unchanged")
        # 对过度裁剪、错误返回值及插件异常保留原文，不阻塞采集。
        if (not isinstance(candidate, str) or len(candidate.strip()) < 80
                or len(candidate) >= len(text) or len(candidate.strip()) * 7 < len(text)):
            logger.warning(f"source_cleaner fallback source={source} reason=invalid_size")
            return CleaningResult(text, "fallback")
        logger.info(f"source_cleaner source={source} before={len(text)} after={len(candidate)}")
        return CleaningResult(candidate, "cleaned")
    except Exception as exc:
        logger.warning(f"source_cleaner fallback source={source} reason={type(exc).__name__}")
        return CleaningResult(text, "fallback")
