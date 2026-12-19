import pytest

from IntelligenceCrawler.CrawlerGovernanceCore import CrawlSession
from Scrubber.source_cleaners import stats
from Scripts.source_cleaning_report import render
from ServiceComponent.collected_data import CollectedData
from Workflow.CommonFlowUtility import CrawlContext


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "stats.db"
    monkeypatch.setattr(stats, "DB_PATH", path)
    return path


def test_accepted_only_and_uuid_deduplication(db):
    ctx = CrawlContext("elpais", "test", "-", None, domain_name="news",
                       record_cleaning=stats.record_cleaning)
    data = CollectedData(UUID="1", title="title", token="-", informant="https://elpais.com/test",
                         content="西班牙" * 80 + "\nSeguir leyendo")
    for response, expected in [("error", CrawlSession.Cached), ("rejected", CrawlSession.Skip)]:
        ctx._submit_collected_data = lambda *_: {"resp": response}
        with pytest.raises(expected):
            ctx.submit_collected_data("news", data)
    assert not db.exists()
    ctx._submit_collected_data = lambda *_: {"resp": "queued"}
    ctx.submit_collected_data("news", data)
    ctx.submit_collected_data("news", data)
    row, = stats.summarize(0, 2**40, daily=True)
    assert row["articles"] == row["matched"] == row["cleaned"] == 1
    assert row["kept"] == 240 and row["removed"] == len("\nSeguir leyendo")
    assert row["day"] and row["fallback"] == 0


def test_weighted_totals_include_untouched_and_fallback(db, capsys):
    assert not stats.summarize(0, 2**40)
    stats.record_cleaning("news", "abc", "1", "cleaned", 400, 100)
    stats.record_cleaning("news", "abc", "2", "fallback", 100, 100)
    stats.record_cleaning("news", "abc", "3", "unchanged", 100, 100)
    stats.record_cleaning("industry", "other", "1", "unconfigured", 400, 400)
    row, = stats.summarize(0, 2**40, domain="news", source="abc")
    assert row["matched"] == 3 and row["fallback"] == 1 and row["removed"] == 300
    plugin_row, = stats.summarize(0, 2**40, matched_only=True)
    assert plugin_row["articles"] == 3 and plugin_row["original"] == 600
    render(stats.summarize(0, 2**40, daily=True, matched_only=True))
    daily = capsys.readouterr().out
    assert "当日合计" in daily and daily.strip().endswith("50.00%")
    assert not stats.summarize(0, 1)
    render(stats.summarize(0, 2**40))
    assert capsys.readouterr().out.strip().endswith("30.00%")


def test_stats_error_does_not_retry_accepted_submission(db):
    db.mkdir()
    ctx = CrawlContext("other", "test", "-", None, domain_name="news",
                       record_cleaning=stats.record_cleaning)
    ctx._submit_collected_data = lambda *_: {"resp": "queued"}
    ctx.submit_collected_data("news", CollectedData(
        UUID="1", title="title", token="-", informant="https://example.org/", content="x"*100))
    assert ctx.crawl_cache.cache_len() == 0
