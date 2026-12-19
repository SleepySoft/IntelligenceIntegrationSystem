import logging
import pytest

from Scrubber.source_cleaners import PLUGINS, clean_content, elpais
from ServiceComponent.collected_data import CollectedData
from Workflow.CommonFlowUtility import CrawlContext
from IntelligenceCrawler.CrawlerGovernanceCore import CrawlSession

BODY = "The report quotes an eyewitness and cites 2026 figures. " * 6
LOGGER = logging.getLogger(__name__)


def clean(name, text):
    return clean_content(name, "https://" + PLUGINS[name][0] + "/article", text, LOGGER)


@pytest.mark.parametrize("name,extra", [
    ("elpais", "\n\nSeguir leyendo"),
    ("elpais", "\n## Archivado En\n  * [tag](/noticias/tag/#?rel=arch)\nsindicacion_ep_pie_articulos"),
    ("bbc", "\n## Related topics\n\n  * [Politics](/news/topics/id)"),
    ("nhk", "\n## あわせて読みたい\n\nA\n12月12日 14:15\nB\n12月12日 11:45"),
    ("abc", "\n## Promotion\n\n[](https://iview.abc.net.au/show/ad?utm_source=abc_news_article_banner)"),
    ("abc", "\nShare options\n\n  * Copy link\n  * [Facebook](https://www.facebook.com/sharer)\n\n"
            "See more ABC coverage in your search results\n\n[Make ABC a preferred source in\n"
            "Google](https://www.google.com/preferences/source?q=https://www.abc.net.au)"),
    ("aljazeera", "\nshare-nodes\n\nShare\n\n[facebook](https://www.facebook.com/sharer/test)"
                  "\n\ngoogleAdd Al Jazeera on Googleinfo"),
    ("rfi", "\n**Newsletter** Recevez toute l'actualité internationale directement dans votre\n"
            "boite mail\n\n[Je m'abonne](https://emailing.rfi.fr/fr/subscribe)\n\n"
            "Suivez toute l'actualité internationale en téléchargeant l'application RFI\n\n"
            "[]() []()\n\nPartager :\n\n  * [ ](https://example.org/intent/share)"),
])
def test_marked_blocks_and_idempotence(name, extra):
    cleaned = clean(name, BODY + extra)
    assert cleaned.strip() == BODY.strip()
    assert clean(name, cleaned) == cleaned


def test_recommendations_do_not_eat_later_reporting():
    block = "## Recommended Stories\n\nlist of 1 items\n\n  * list 1 of 1[link](/news/story)\n\nend of list"
    text = BODY + "\n\n" + block + "\n\nThe minister denied it."
    assert clean("aljazeera", text) == text.replace(block, "")
    for name in PLUGINS:
        plain = BODY + "\n## Promotion\nShare options\n## Related topics\nThe story continues."
        assert clean(name, plain) == plain


def test_wrong_source_unsafe_output_and_failure(monkeypatch):
    text = BODY + "\nSeguir leyendo"
    assert clean_content("elpais", "https://elpais.com.example.org/", text, LOGGER) == text
    assert clean_content("other", "https://elpais.com/", text, LOGGER) == text
    for fn in [lambda _: None, lambda _: "", lambda _: "x", lambda _: 1 / 0]:
        monkeypatch.setattr(elpais, "clean", fn)
        assert clean("elpais", text) == text


def test_clean_before_submit_and_retry_original():
    ctx = CrawlContext("elpais", "test", "test", None, domain_name="news")
    data = CollectedData(UUID="uid", token="-", informant="https://elpais.com/article",
                         title="Title", content=BODY + "\nSeguir leyendo")
    sent = []
    ctx._submit_collected_data = lambda _, payload, timeout: sent.append(payload) or {"resp": "error"}
    with pytest.raises(CrawlSession.Cached):
        ctx.submit_collected_data("elpais/rss", data)
    cached, group = ctx.check_get_cached_data(data.informant)
    assert cached.content.endswith("Seguir leyendo")
    ctx._submit_collected_data = lambda _, payload, timeout: sent.append(payload) or {"resp": "queued"}
    ctx.submit_collected_data(group, cached)
    assert [x.content for x in sent] == [BODY, BODY]
    assert all(x.UUID == "uid" and x.title == "Title" and x.domain == "news" for x in sent)


def test_review_daily_patterns_count_articles_not_occurrences(capsys):
    from Scripts.review_source_cleaners import review

    rows = [{"informant": "https://example.org/article", "content": "Promo\nPromo\nOnce"}]
    rows.extend([{"informant": "https://example.org/other", "content": "Promo\nTwice"}] * 2)
    stats = review(rows, len, "example.org", 3)
    assert stats["example.org"]["articles"] == 3
    assert stats["example.org"]["before"] == stats["example.org"]["after"]
    output = capsys.readouterr().out
    assert "3  Promo" in output and "Twice" not in output
