"""清理模式：只处理文末 Promotion 的 iView 活动横幅和同时包含分享链接、Google 偏好推广的分享栏。"""


def clean(text: str) -> str:
    body, marker, ad = text.rpartition("\n## Promotion\n")
    if (marker and ad.strip().startswith("[](https://iview.abc.net.au/")
            and "abc_news_article_banner" in ad and "\n\n" not in ad.strip()
            and ad.rstrip().endswith(")")):
        text = body.rstrip()
    body, marker, tail = text.rpartition("\nShare options\n")
    if (marker and tail.strip().startswith(("* Copy link", "*   * [](https://www.facebook.com/"))
            and "facebook.com/sharer" in tail and len(tail.strip().split("\n\n")) == 3
            and "See more ABC coverage in your search results" in tail
            and tail.rstrip().endswith("Google](https://www.google.com/preferences/source?q=https://www.abc.net.au)")):
        return body.rstrip()
    return text
