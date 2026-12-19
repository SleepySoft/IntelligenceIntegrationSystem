import json

from IntelligenceDomains.industry import create_domain
from IntelligenceDomains.industry.prompt_v8 import _EXAMPLE
from Scripts.industry_v9_shadow_report import metrics, summarize


def test_v9_protocol_and_coverage():
    for enabled in (False, True):
        cat = create_domain(subsystem_config={"text_recovery": enabled}).prompt_catalog
        assert cat.protocol_for(9) is cat.protocol_for(2)
        assert cat.spec_for(2).shadow_only and cat.sampling_versions() == [9]
        text = cat.text_for(9)
        assert len(text) < 0.6 * len(cat.text_for(2))
        assert "禁止phase=pending" in text and "禁止将综述缩成个案" in text
        assert _EXAMPLE.strip() in text
        cat.protocol_for(9).validate_result(json.loads(_EXAMPLE.splitlines()[1]))


def test_report_counts_failed_first_and_recovery():
    def row(uid, error=None, fingerprint=None):
        return dict(uuid=uid, error_class=error, validation_fingerprint=fingerprint,
                    tokens=100, output=5)
    s = summarize([row("a", "semantic_rule"), row("a"), row("b", None, "text_r1:REASON"),
                   row("c", "schema_shape"), row("d")])
    assert (s["items"], s["first_usable"], s["first_strict"], s["tokens"]) == (4, 2, 1, 500)
    assert metrics(dict(EVENT_BRIEF="一二三四五六七八", REASON="一二三四五六七八"), None)["repeated_8grams"] == 1
