"""v54 仅改 news 文本：用生产子集校验器验证示例、反例和目录无损性。"""

import json
from dataclasses import replace

import pytest

from event_engine.core.registry import PredicateRegistry
from IntelligenceDomains.news.prompt import (
    EVENT_ANALYSIS_PROMPT_V48,
    EVENT_V4_PROMPT_CATALOG,
)
from IntelligenceDomains.news.prompt_v54 import build_event_v54_prompt
from IntelligenceDomains.news.schema import DEFAULT_EVENT_REGISTRY, RATE_LEVELS
from ServiceComponent.analysis_messages import build_analyze_message


def _examples():
    # 直接解析模型实际看到的三个 JSON 示例，不另写一份容易漂移的 fixture。
    return [json.loads(row) for row in build_event_v54_prompt().splitlines()
            if row.startswith("{")]


def _validate(payload):
    return EVENT_V4_PROMPT_CATALOG.protocol_for(48).validate_result(payload)


def test_v54_static_prefix_and_compaction():
    prompt = build_event_v54_prompt()
    assert len(prompt) < len(EVENT_ANALYSIS_PROMPT_V48) * 0.5  # 仅字符预算，非 token
    for content in ("甲厂完成试制。", "另一个新闻样本。"):
        messages = build_analyze_message(prompt, {"UUID": "test", "content": content})
        assert [m["role"] for m in messages] == ["system", "user"]
        assert messages[0]["content"] == prompt
        assert messages[1]["content"].endswith(content)
    for name, items in RATE_LEVELS.items():
        row = next(line for line in prompt.splitlines() if line.startswith(name + "："))
        for word, _score, gloss, note in items:
            assert word in row and gloss in row and note in row


def test_v54_registry_preserves_every_id_definition_and_role():
    registry = DEFAULT_EVENT_REGISTRY
    prompt = build_event_v54_prompt(registry)
    guide = prompt.split("登记目录：", 1)[1].split("仅登记谓词可追加", 1)[0]
    _, common_text, *rows = guide.strip().splitlines()
    common = set(common_text.split("：", 1)[1].split("。", 1)[0].split(","))
    assert len(rows) == len(registry)
    for row, (key, spec) in zip(rows, registry.items(), strict=True):
        label, roles = row.rsplit(" | ", 1)
        marked, definition = label.split(" ", 1)
        assert marked.rstrip("*") == key
        assert definition == (spec.definition or spec.label or key)
        frame = spec.allowed_frames[0] if spec.allowed_frames else spec.frame
        assert marked.endswith("*") == (frame.agency.value == "unknown")
        names = [] if roles == "无" else roles.split(",")
        assert common | {v.rstrip("+") for v in names} == set(spec.role_groups)
        assert {v[:-1] for v in names if v.endswith("+")} == set(spec.required_roles)


def test_v54_custom_registry_does_not_leak_lifecycles():
    spec = DEFAULT_EVENT_REGISTRY["produce"]
    registry = PredicateRegistry({
        "produce": spec,
        "custom": replace(spec, predicate_id="custom", lifecycle=None, required_roles=("product",)),
    })
    prompt = build_event_v54_prompt(registry)
    assert "custom：无" in prompt and "全部登记ID：" not in prompt
    assert "product+" in prompt and "value\":\"completed" not in prompt
    assert "phase=" in next(line for line in prompt.splitlines() if line.startswith("produce："))


def test_v54_json_examples_and_bridge():
    low, high, opened = _examples()
    assert _validate(low).is_non_intelligence
    result = _validate(high)
    assert result.EVENT_EXTRACTION.primary_event_id == "E1"
    assert result.EVENT_EXTRACTION.events[0].core.predicate.id == "produce"
    assert result.RATE["影响广度"] == 3
    high["EVENT_EXTRACTION"]["events"] = [opened]
    result = _validate(high)
    assert result.EVENT_EXTRACTION.events[0].core.frame.agency == "agentive"


@pytest.mark.parametrize("field,limit", [
    ("EVENT_BRIEF", 100), ("REASON", 100), ("EVENT_TITLE", 30), ("IMPACT", 100),
])
def test_v54_strict_length_boundaries(field, limit):
    _, high, _ = _examples()
    high[field] = "甲" * limit
    _validate(high)
    high[field] += "。"
    with pytest.raises(ValueError, match=field):
        _validate(high)


@pytest.mark.parametrize("failure", [
    "frame", "surface", "phase", "unregistered", "amount", "before", "time", "too_many",
])
def test_v54_does_not_silently_repair_semantic_errors(failure):
    _, high, opened = _examples()
    events = high["EVENT_EXTRACTION"]["events"]
    if failure in {"frame", "surface", "phase"}:
        events[0] = opened
    if failure == "frame":
        opened["frame"] = {"topology": "targeted", "agentive": True}
    elif failure == "surface":
        del opened["predicate"]["surface"]
    elif failure == "phase":
        opened["qualifiers"] = [{"type": "phase", "value": "planned"}]
    elif failure == "unregistered":
        events[0]["predicate"]["id"] = "not_a_real_predicate"
    elif failure == "amount":
        events[0]["attributes"] = {"amount": {"type": "number", "value": 5, "unit": "元"}}
    elif failure == "before":
        events[0]["attributes"] = {"value_before": {"type": "money", "value": 5, "currency": "USD"}}
    elif failure == "time":
        expr = {"normalized": "2026", "surface": "2026年"}
        events[0]["time"] = {"event_time": expr, "start_time": expr}
    else:
        events.extend([dict(opened, is_primary=False) for _ in range(3)])
    with pytest.raises(ValueError):
        _validate(high)
