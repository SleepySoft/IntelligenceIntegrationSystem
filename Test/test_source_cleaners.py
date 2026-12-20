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


@pytest.mark.parametrize("name,extra", [
    ("guardian", "## Comments (...)\n\nSign in or create your Guardian account to join the discussion"),
    ("jpost", "*See more Israeli sports coverage at www.sportsrabbi.com/en*"),
    ("ntv", "This is a modal window.\n\n- Geçerli zamana ait video URL'sini kopyala"),
    ("france24", "Mots-clés associés à la vidéo"),
    ("cbc", "**MORE TOP STORIES**\n\n  * [one](/news/one)\n  * [two](/news/two)"),
    ("dw", "Send us your feedback\n\n## Your feedback"),
    ("chinanews", "[](https://corporbank-\nsimp.icbc.com.cn/frame/web/index.html?"
     "url=/ebankloanweb/protalpage/netLoanNewPage.jsp&height=1310&headerIndex=0)  \n---  \n  \n"),
])
def test_second_batch_dispatch(name, extra):
    text = BODY + "\n\n" + extra
    assert clean(name, text).strip() == BODY.strip()
    assert clean(name, BODY) == BODY
    assert clean_content(name, "https://example.org/", text, LOGGER) == text


def test_exact_templates_preserve_text_and_unknown_variants():
    from Scrubber.source_cleaners import chinanews, france24

    for name, templates in [("chinanews", chinanews._PANELS), ("france24", [france24._PRIVACY])]:
        for template in templates:
            assert clean(name, template + "\n\n" + BODY) == BODY
            changed = template.replace("\n\n", "\n\nArticle paragraph.\n\n", 1) + "\n\n" + BODY
            assert clean(name, changed) == changed
            short = template + "\n\nShort"
            assert clean(name, short) == short


@pytest.mark.parametrize("name,component", [
    ("dw", '[](https://www.facebook.com/sharer/sharer.php?u=https://p.dw.com/p/x%3DSharingButton\n'
     '"External link\n— share this page with\nFacebook")'),
    ("cbc", "Duration\n\nclosed caption\n\n10:26"),
    ("france24", "Pour afficher ce contenu YouTube, il est nécessaire d'autoriser les cookies "
     "de mesure d'audience et de publicité."),
    ("jpost", "For more stories from The Media Line go to [themedialine.org](https://themedialine.org/)"),
])
def test_inline_component_keeps_following_paragraph(name, component):
    tail = "Confirmed details. *This is a developing story.*"
    result = clean(name, BODY + "\n\n" + component + "\n\n" + tail)
    assert component not in result and result.startswith(BODY) and result.endswith(tail)
    assert clean(name, result) == result


def test_preserve_unmarked_content():
    for name, paragraph in [
        ("dw", '[](https://example.org/)\n"External link — share this page with SMS")'),
        ("guardian", "## Comments (...)\n\nSign in or create your Guardian account to join the discussion"),
        ("ntv", "This is a modal window."),
        ("cbc", "**MORE TOP STORIES**\n\n  * [one](/news/one)\n  * [two](/news/two)"),
        ("france24", "Mots-clés associés à la vidéo"),
    ]:
        text = BODY + "\n\n" + paragraph + "\n\n" + BODY
        assert clean(name, text) == text


def test_registered_cleaners_document_patterns():
    from importlib import import_module

    for name in PLUGINS:
        module = import_module("Scrubber.source_cleaners." + name)
        assert module.__doc__.startswith("清理模式")
        assert callable(module.clean)
