from copy import deepcopy
from unittest.mock import Mock

import pytest

from CrawlTasks.news.crawler_config_nhk import CRAWLER_CONFIG as CONFIG
from IntelligenceCrawler.CrawlerCodeGenerator import CrawlerCodeGenerator
from IntelligenceCrawler.Fetcher import PlaywrightFetcher, RequiredActionFailed
from IntelligenceCrawler.PlaygroundConfigState import PlaygroundConfigState
from IntelligenceCrawler.URLFilter import validate_url_filter_samples


def test_nhk_filters_and_action_roundtrip():
    assert set(CONFIG["entry_points"]) == {"cat1", "cat4", "cat5", "cat6"}
    assert validate_url_filter_samples(CONFIG) == []
    assert CONFIG["content_handler"] is CONFIG["exception_handler"] is None
    state = PlaygroundConfigState()
    projection = deepcopy(CONFIG)
    state.capture(CONFIG, projection)
    assert state.merge(projection) == CONFIG
    projection["e_fetcher_init_param"]["timeout_s"] = 35
    assert state.merge(projection) == projection
    namespace = {}
    exec(CrawlerCodeGenerator().generate_code_from_config(CONFIG), namespace)
    assert namespace["CRAWLER_CONFIG"]["e_fetcher_kwargs"] == CONFIG["e_fetcher_kwargs"]


@pytest.mark.parametrize("mode", ["confirmed", "continue", "missing", "still_preview"])
def test_nhk_only_uses_overseas_continue_and_requires_body(mode):
    page, body, button = Mock(), Mock(), Mock()

    def locate(selector):
        if "main .c-part p" in selector:
            return body
        assert "dialog" in selector and "確認して進む / Continue" in selector
        return button

    page.locator.side_effect = locate
    if mode != "confirmed":
        body.wait_for.side_effect = [TimeoutError, None if mode == "continue" else TimeoutError]
    if mode == "missing":
        button.wait_for.side_effect = TimeoutError
    run = PlaywrightFetcher._execute_interaction_sequences
    if mode in ("missing", "still_preview"):
        with pytest.raises(RequiredActionFailed):
            run(Mock(), page, CONFIG["e_fetcher_kwargs"])
    else:
        run(Mock(), page, CONFIG["e_fetcher_kwargs"])
    assert button.click.call_count == int(mode in ("continue", "still_preview"))
    assert body.wait_for.call_count == (1 if mode == "confirmed" else 2)
