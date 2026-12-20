"""清理模式：只移除文末评论登录框和 First Thing 固定订阅、联系页脚，保留正文中的订阅讨论。"""


_FOOTERS = (
    "## Comments (...)\n\nSign in or create your Guardian account to join the discussion",
    "**Sign up**\n\nFirst Thing is delivered to thousands of inboxes every weekday. "
    "If you’re not already signed up, [subscribe now](https://www.theguardian.com/info/"
    "2018/sep/17/guardian-us-morning-briefing-sign-up-to-stay-informed).\n\n"
    "**Get in touch**\n\nIf you have any questions or comments about any of our newsletters "
    "please email [newsletters@theguardian.com](mailto:newsletters@theguardian.com)",
)


def clean(text: str) -> str:
    for footer in _FOOTERS:
        if text.rstrip().endswith("\n" + footer):
            text = text.rstrip()[:-len(footer)].rstrip()
    return text
