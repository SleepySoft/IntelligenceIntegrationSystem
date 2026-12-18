"""行业文案容差的协议隔离、归档、计量与回滚。"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tenacity import wait_none

from IntelligenceDomains.industry import create_domain
from IntelligenceDomains.industry.storage import IndustryArchivedDataV4
from ServiceComponent.adapters import EventV4PipelinePorts
from ServiceComponent.runtime import HubEvent
from test_dual_prompt_shadow import _make_registry
from test_industry_domain import _valuable_result
from test_event_v4_pipeline_adapter import FakeArchiveRepository, FakeClientManager, _original


def recover(raw):
    domain = create_domain(subsystem_config={"text_recovery": True})
    return domain.prompt_catalog.protocol_for(2).validate_result(raw)


@pytest.mark.parametrize("field,old,new", [
    ("EVENT_TITLE", 30, 48), ("EVENT_BRIEF", 100, 160),
    ("IMPACT", 100, 140), ("REASON", 100, 140),
])
def test_limits_and_isolation(field, old, new):
    strict = create_domain().prompt_catalog.protocol_for(2).validate_result
    sample = _valuable_result(**{field: "甲" * old})
    assert strict(sample) == recover(sample)
    sample[field] = "甲" * new
    original = deepcopy(sample)
    result = recover(sample)
    assert original == sample and getattr(result, field) == sample[field]
    assert result._recovered_text_fields == (field,)
    with pytest.raises(ValueError):
        strict(sample)
    for version in (7, 8):
        with pytest.raises(ValueError):
            create_domain(subsystem_config={"text_recovery": True}).prompt_catalog.protocol_for(
                version).validate_result(sample)
    sample[field] += "乙"
    with pytest.raises(ValueError):
        recover(sample)


def test_no_change_to_semantic_or_other_limits():
    for changes in ({"EVENT_TEXT": "甲"*2001}, {"TIPS": "甲"*101},
                    {"RATE": {}}, {"SUB_CATEGORY": ["invalid"]}, {"extra": True}):
        with pytest.raises(ValueError):
            recover(_valuable_result(EVENT_TITLE="甲"*38, **changes))
    raw = _valuable_result(REASON="甲"*120)
    del raw["EVENT_EXTRACTION"]["events"][0]["roles"]["employer"]
    with pytest.raises(ValueError, match="missing required roles"):
        recover(raw)
    low = dict(TAXONOMY="NonIntelligence", REASON="甲"*120, RATE={})
    with pytest.raises(ValueError, match="NON_INTELLIGENCE_REASON"):
        recover(low)
    with pytest.raises(ValueError):
        recover(dict(low, NON_INTELLIGENCE_REASON="no_company_action"))
    assert recover(dict(low, REASON="短", NON_INTELLIGENCE_REASON="no_company_action")).is_non_intelligence


def test_storage_and_tracing():
    repository = FakeArchiveRepository()
    registry, contexts = _make_registry(repository)
    assert registry.require("industry").subsystems.shadow.sample_rate == 0.01
    news = registry.require("news").subsystems.shadow
    assert news.enabled and news.versions == (55,) and news.sample_rate == 0.005
    stats = Mock()
    responses = [_valuable_result(EVENT_TITLE="甲"*40, EVENT_BRIEF="乙"*140)]
    ports = EventV4PipelinePorts(
        SimpleNamespace(default_name="news", resolve=contexts.get),
        FakeClientManager(), domain_registry=registry, archive_repository=repository,
        analysis_stats=stats, analyzer=lambda *a, **kw: responses.pop(), retry_wait=wait_none(),
    )
    result = ports.analyze(HubEvent("analysis.requested", _original(), "industry"))
    assert result.accepted
    stats.record_attempt.assert_called_once()
    call = stats.record_attempt.call_args.kwargs
    assert call["validation_fingerprint"] == "text_r1:EVENT_BRIEF,EVENT_TITLE"
    assert call["error_class"] is None and call["attempt_no"] == 1
    payload = result.payload.archive.model_dump(mode="json")
    assert "_recovered_text_fields" not in payload
    assert IndustryArchivedDataV4.model_validate(payload).EVENT_BRIEF == "乙"*140
