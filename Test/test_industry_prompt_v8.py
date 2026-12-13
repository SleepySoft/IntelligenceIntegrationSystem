"""行业 v8 只改系统消息；直接用消息里的两个示例回归生产协议。"""

import hashlib
import json
from dataclasses import replace

import pytest

from IntelligenceDomains.industry.prompt import (
    build_industry_prompt_v2,
    validate_industry_core_result,
)
from IntelligenceDomains.industry.prompt_v8 import _predicate_catalog, build_industry_prompt_v8
from IntelligenceDomains.industry.schema import DEFAULT_EVENT_REGISTRY, RATE_LEVELS
from ServiceComponent.analysis_messages import build_analyze_message


def _examples():
    return [json.loads(line) for line in build_industry_prompt_v8().splitlines()
            if line.startswith('{"TAXONOMY"')]


def test_industry_v8_frozen_static_prefix_and_complete_rating_vocabulary():
    prompt = build_industry_prompt_v8()
    assert hashlib.sha256(prompt.encode()).hexdigest() == (
        "da58aa14741bc87676efa82a1981ee8a7d15dabf8ed66e5d017455a07aec87d5"
    )
    assert len(prompt) < len(build_industry_prompt_v2()) / 2  # 字符，不是 Token
    for key, levels in RATE_LEVELS.items():
        line = next(line for line in prompt.splitlines() if line.startswith(key + "："))
        assert [item.split("(")[0] for item in line.split("：", 1)[1].split("<")] == [
            choice[0] for choice in levels
        ]
    request = build_analyze_message(prompt, {"UUID": "v8-test", "content": "单独输入"})
    assert request[0] == {"role": "system", "content": prompt}
    assert "单独输入" not in prompt and "单独输入" in request[1]["content"]


def test_industry_v8_directory_decodes_to_all_registry_fields():
    # 验证实际渲染的行，而不是断言某几个关键词存在。
    lines = _predicate_catalog(DEFAULT_EVENT_REGISTRY).splitlines()
    common = set(lines[2].split("：")[1].split(","))
    assert common == {"source", "destination", "target", "beneficiary", "instrument", "location"}
    seen = set()
    lifecycle = {}
    for line in lines[4:]:
        if line.startswith("L"):
            code, text = line.split("：")
            lifecycle[code] = dict(pair.split("=") for pair in text.split("；"))
        elif line.startswith(("A ", "B ")):
            group, frames, code = line.split()
        else:
            key, label, definition, roles = line.split("|")
            assert key not in seen
            seen.add(key)
            spec = DEFAULT_EVENT_REGISTRY[key]
            assert (label, definition) == (spec.label, spec.definition)
            fields = roles.split(",") if roles else []
            allowed = {item.removesuffix("+") for item in fields}
            if group == "A":
                allowed |= common
            assert allowed == set(spec.role_groups)
            assert {item[:-1] for item in fields if item.endswith("+")} == set(spec.required_roles)
            assert frames.split(";") == [
                f"{f.dynamics.value}/{f.topology.value}/{f.agency.value}"
                for f in spec.allowed_frames or (spec.frame,)
            ]
            assert lifecycle[code] == {
                kind: "/".join(sorted({v for edge in edges for v in edge}))
                for kind, edges in spec.lifecycle.transitions.items()
            }
    assert seen == set(DEFAULT_EVENT_REGISTRY)
    assert len(seen) == 93


def test_industry_v8_lifecycle_is_not_a_global_union():
    registry = {"layoff": replace(DEFAULT_EVENT_REGISTRY["layoff"], lifecycle=None)}
    prompt = build_industry_prompt_v8(registry)
    assert "L1：无" in prompt and "L1：authorization" not in prompt
    assert "increase_output" not in _predicate_catalog(registry)
    assert '"id":"increase_output"' not in prompt


def test_industry_v8_examples_bridge_without_new_codec():
    negative, positive = _examples()
    assert validate_industry_core_result(negative).is_non_intelligence
    result = validate_industry_core_result(positive)
    assert result.RATE["事实确定性"] == 8
    extraction = result.EVENT_EXTRACTION
    assert extraction.primary_event_id == "E1"
    event = extraction.events[0]
    assert event.core.predicate.id == "increase_output"
    assert event.core.frame.topology == "targeted"
    assert event.core.attributes.delta.value == 20
    assert event.qualifiers[0].value == "planned"
    assert event.relations == []
    negative["EVENT_EXTRACTION"] = positive["EVENT_EXTRACTION"]
    with pytest.raises(ValueError, match="must not contain EVENT_EXTRACTION"):
        validate_industry_core_result(negative)


@pytest.mark.parametrize("field,limit", [
    ("EVENT_TITLE", 30), ("EVENT_BRIEF", 100), ("REASON", 100),
    ("IMPACT", 100), ("TIPS", 100), ("EVENT_TEXT", 2000),
])
def test_industry_v8_short_budgets_do_not_change_hard_limits(field, limit):
    _, example = _examples()
    example[field] = "字" * limit
    assert getattr(validate_industry_core_result(example), field) == example[field]
    example[field] += "。"
    with pytest.raises(ValueError, match="string_too_long"):
        validate_industry_core_result(example)


def test_industry_v8_requires_registered_roles_and_honors_open_predicate_limits():
    _, example = _examples()
    event = example["EVENT_EXTRACTION"]["events"][0]
    del event["roles"]["product"]
    with pytest.raises(ValueError, match="missing required roles"):
        validate_industry_core_result(example)
    event["predicate"] = {"id": None, "surface": "触底", "gloss": "经营指标触及低点"}
    event["roles"] = {"subject": [{"name": "毛利率", "type": "topic"}]}
    event["frame"] = {"dynamics": "change", "topology": "intrinsic", "agency": "unknown"}
    with pytest.raises(ValueError, match="unsupported intention"):
        validate_industry_core_result(example)
    del event["qualifiers"]
    assert validate_industry_core_result(example).EVENT_EXTRACTION.events[0].core.predicate.id is None
    del event["predicate"]["surface"]
    with pytest.raises(ValueError, match="predicate.surface"):
        validate_industry_core_result(example)
