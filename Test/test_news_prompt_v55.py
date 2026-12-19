from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from IntelligenceDomains.news import create_domain
from ServiceComponent import shadow_budget
from test_news_prompt_v54 import _examples


catalog = create_domain().prompt_catalog
validate = catalog.protocol_for(55).validate_result


def test_registry_and_sampling():
    prompt = catalog.text_for(55)
    assert catalog.sampling_versions() == [55] and catalog.spec_for(48).shadow_only
    assert len(prompt) < len(catalog.text_for(48))
    for key, spec in create_domain().event_registry.items():
        row = next(line for line in prompt.splitlines() if line.startswith(f"- {key} | "))
        assert "FRAME=" in row and " | L" in row
        for role in spec.required_roles:
            assert role+"+" in row


@pytest.mark.parametrize("key,limit", [("EVENT_TITLE", 48), ("EVENT_BRIEF", 160),
                                      ("REASON", 140), ("IMPACT", 140)])
def test_r1_text_archive(key, limit):
    low, high, _ = _examples()
    assert validate(high) == catalog.protocol_for(48).validate_result(high)
    high[key] = "字"*limit
    assert validate(high)._recovery_tag == "news_r1:"+key
    from ServiceComponent.event_v4_archive import ArchivedDataV4
    archive = ArchivedDataV4(**validate(high).model_dump(), UUID="sample", INFORMANT="source")
    assert getattr(archive, key) == high[key]
    with pytest.raises(ValueError):
        catalog.protocol_for(48).validate_result(high)
    high[key] += "字"
    with pytest.raises(ValueError):
        validate(high)
    low["REASON"] = "字"*120
    with pytest.raises(ValueError):
        validate(low)


def test_structural_repair_does_not_infer():
    _, high, opened = _examples()
    high["EVENT_EXTRACTION"]["events"] = [opened]
    opened["predicate"]["frame"] = opened.pop("frame")
    opened["roles"]["actor"] = opened["roles"]["actor"][0]
    original = deepcopy(high)
    result = validate(high)
    assert result._recovery_tag == "news_r1:frame,singleton"
    assert high == original and "_recovery_tag" not in result.model_dump()
    opened["qualifiers"] = [{"type":"phase","value":"pending"}]
    with pytest.raises(ValueError):
        validate(high)
    del opened["qualifiers"]
    del opened["predicate"]["surface"]
    with pytest.raises(ValueError):
        validate(high)


def test_daily_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(shadow_budget, "DATA_PATH", tmp_path)
    def reserve(i):
        return shadow_budget.reserve_shadow("news", "experiment", str(i), 10)
    assert reserve(0) and not reserve(0)
    with ThreadPoolExecutor(5) as pool:
        assert sum(pool.map(reserve, range(1, 30))) == 9
    assert not reserve(31)
