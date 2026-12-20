"""NHK 海外版文字新闻。确认框与已完成确认的正文页共用同一套动作。"""

# === Crawler Configuration ===
CRAWLER_CONFIG = {
    # === Components init parameters ===

    'd_fetcher_name': 'RequestsFetcher',
    'd_fetcher_init_param': {'log_callback': print, 'proxy': None, 'timeout_s': 30},

    'e_fetcher_name': 'PlaywrightFetcher',
    'e_fetcher_init_param': {'log_callback': print, 'proxy': None, 'timeout_s': 30, 'stealth': True, 'pause_browser': False, 'render_page': True},

    'discoverer_name': 'RSSDiscoverer',
    'discoverer_init_param': {'verbose': False},

    'extractor_name': 'TrafilaturaExtractor',
    'extractor_init_param': {'verbose': False},

    # ======== Crawl parameters ========

    'entry_points': {
        'cat4': 'https://www.nhk.or.jp/rss/news/cat4.xml',
        'cat1': 'https://www.nhk.or.jp/rss/news/cat1.xml',
        'cat6': 'https://www.nhk.or.jp/rss/news/cat6.xml',
        'cat5': 'https://www.nhk.or.jp/rss/news/cat5.xml',
    },
    'period_filter': (None, None),
    'channel_filter': {'channel_list_filter': []},
    'd_fetcher_kwargs': {'wait_until': 'networkidle', 'wait_for_selector': None, 'wait_for_timeout_s': 20, 'scroll_pages': 0},
    'e_fetcher_kwargs': {
        'wait_until': 'domcontentloaded',
        'wait_for_timeout_s': 20,
        'scroll_pages': 0,
        # 已确认的同一浏览器上下文直接取正文。海外版确认会触发多次跳转。
        'post_extra_action': [
            {'action': 'wait', 'selector': 'main .c-part p >> nth=0',
             'timeout': 3000, 'success': 'STOP_OK'},
            # 未出现海外版确认按钮时，仅等待正文，不操作其他弹窗。
            {'action': 'wait', 'selector': ':is(dialog, [role="dialog"]) button:has-text("確認して進む / Continue")',
             'timeout': 5000, 'fail': 2},
            {'action': 'click', 'selector': ':is(dialog, [role="dialog"]) button:has-text("確認して進む / Continue")',
             'timeout': 60000},
            {'action': 'wait', 'selector': 'main .c-part p >> nth=0',
             'timeout': 15000, 'fail': 'STOP_FAIL'},
        ],
    },
    'url_filter': {
        'allowed_hosts': ['news.web.nhk'],
        'path_includes': ['/newsweb/na/'],
        'query_policy': 'reject',
    },
    'url_filter_samples': [
        {'url': 'https://news.web.nhk/newsweb/na/nd-20261220de94537', 'allowed': True},
        {'url': 'https://news.web.nhk/newsweb/', 'allowed': False},
        {'url': 'https://news.web.nhk/newsweb/na/nd-1?x=1', 'allowed': False},
        {'url': 'https://outside.test/newsweb/na/nd-1', 'allowed': False},
    ],
    'extractor_kwargs': {},

    # === Handler functions (to be implemented by user) ===

    'article_filter': None,
    'content_handler': None,
    'exception_handler': None,
}
