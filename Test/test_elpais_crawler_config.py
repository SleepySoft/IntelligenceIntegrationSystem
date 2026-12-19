from CrawlTasks.news.crawler_config_elpais import CRAWLER_CONFIG
from IntelligenceCrawler.URLFilter import validate_url_filter_samples


def test_elpais_public_feeds_and_scope():
    assert CRAWLER_CONFIG["extractor_name"] == "RSSExcerpt"
    assert CRAWLER_CONFIG["discoverer_name"] == "RSSDiscoverer"
    assert set(CRAWLER_CONFIG["entry_points"]) == {"最新消息", "经济", "商业", "社会", "科学", "国际", "西班牙"}
    assert validate_url_filter_samples(CRAWLER_CONFIG) == []
    assert CRAWLER_CONFIG["content_handler"] is CRAWLER_CONFIG["exception_handler"] is None
