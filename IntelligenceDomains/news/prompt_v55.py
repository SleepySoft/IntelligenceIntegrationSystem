"""新闻 v55。保留 v48 的完整语义说明，折叠重复角色，补充闭集示例。"""
from copy import deepcopy

from pydantic import Field, PrivateAttr, ValidationError

from event_engine.extraction import validate_event_extraction
from .schema import AnalysisResultV4


def build_event_v55_prompt(base, registry):
    # 仅提取每行都有的可选项，保留逐行名称、定义、框架和必填角色。
    lines = base.split("\n")
    common = set.intersection(*(
        set(s.role_groups) - set(s.required_roles) for s in registry.values()
    )) if registry else set()
    rows = []
    groups = {}
    for i, line in enumerate(lines):
        if not line.startswith("- ") or " | roles=" not in line:
            continue
        key = line[2:].split(" | ", 1)[0]
        if key not in registry:
            continue
        prefix, roles = line.rsplit(" | roles=", 1)
        remaining = [r for r in roles.split(",") if r not in {k+"?" for k in common}]
        spec = registry[key]
        rules = "；".join(
            kind+"="+"/".join(sorted({v for edge in edges for v in edge}))
            for kind, edges in sorted(spec.lifecycle.transitions.items()) if edges
        ) if spec.lifecycle else ""
        code = groups.setdefault(rules, f"L{len(groups)+1}")
        lines[i] = prefix + " | " + code + " | " + (",".join(remaining) or "无专属角色")
        rows.append(i)
    if rows:
        legend = ["每行末尾列专属角色。所有登记行另可选：" + "、".join(sorted(common)),
                  "L 组只说明对应行允许的阶段键值，禁止输出组号。"]
        legend.extend(code+"："+(rules or "无") for rules, code in groups.items())
        lines[rows[0]:rows[0]] = legend
    text = "\n".join(lines)
    for field, goal in (("EVENT_TITLE", 18), ("EVENT_BRIEF", 55),
                        ("REASON", 45), ("IMPACT", 45), ("TIPS", 30)):
        text = text.replace(f"- {field}：", f"- {field}：目标{goal}字符，硬限", 1)
    return text + """

# 交付前检查（仅输出结果）
标题和摘要明确谁做了什么，保留拟议、否认等限定。标点和外文逐字符计数。摘要不列清单。简报独立可读，单一事实用一至三句；多方报道先写全局，再逐方保留行动、对象、数值、时序、来源与争议。不要把综述缩成个案。多项独立行动分列，超过三项的其余事实仍写入简报。同一行动的披露和后果不重复建事件。理由写增量，影响写直接后果，提示只写核验点。
逐个动作核对 predicate.surface 是原文连续片段。登记事件不带 frame。开放事件示例（仅一项，勿照抄）：
{"is_primary":true,"predicate":{"id":null,"surface":"试鸣","gloss":"使警报器试响"},"frame":{"dynamics":"process","topology":"targeted","agency":"agentive"},"roles":{"actor":[{"name":"甲厂","type":"organization"}],"target":[{"name":"警报器","type":"equipment"}]}}
frame 与 predicate 同层，agentive 是 agency 的值。时间示例："time":{"event_time":{"normalized":"2026-10-17","surface":"2026年10月17日"}}。不把时间写成限定词，不以发稿时间补事件时间。阶段逐项匹配 L 组；待审不等于已批准，禁止 phase=pending。开放事件的阶段保留在简报中。转述、预测与已发生事实分开，保留主张方和否认方。
属性不增造 casualty、charge 等键。金额前后值用 number 加币种单位，仅 amount 用 money。原文没有单值时保留区间措辞，不推算中点。无法编码的事实保留在简报，不丢主体或改分类。
"""


class NewsShadowResult(AnalysisResultV4):
    """仅用于影子评估，绝不修改生产归档 DTO。"""
    EVENT_TITLE: str | None = Field(None, min_length=1, max_length=48)
    EVENT_BRIEF: str | None = Field(None, min_length=1, max_length=160)
    REASON: str | None = Field(None, max_length=140)
    IMPACT: str | None = Field(None, min_length=1, max_length=140)
    _recovery_tag: str = PrivateAttr(default="")


def recover_news(raw, strict, bridge, registry):
    try:
        return strict(raw)
    except (ValueError, TypeError):
        if not isinstance(raw, dict) or raw.get("TAXONOMY") == "NonIntelligence":
            raise
        candidate = deepcopy(raw)
        extraction = candidate.get("EVENT_EXTRACTION")
        events = extraction.get("events") if isinstance(extraction, dict) else None
        if not isinstance(events, list):
            raise
        fixes = set()
        for e in events:
            if not isinstance(e, dict):
                raise
            for key in ("time", "context", "attributes"):
                if e.get(key) == {}:
                    del e[key]
                    fixes.add("empty")
            roles = e.get("roles")
            if isinstance(roles, dict):
                for role, v in roles.items():
                    if isinstance(v, dict) and "name" in v and "type" in v:
                        roles[role] = [v]
                        fixes.add("singleton")
            pred = e.get("predicate")
            if not isinstance(pred, dict) or "id" not in pred or pred["id"] not in (None, "null"):
                continue
            if isinstance(pred.get("frame"), dict) and "frame" not in e:
                e["frame"] = pred.pop("frame")
                fixes.add("frame")
            if isinstance(e.get("gloss"), str) and "gloss" not in pred:
                pred["gloss"] = e.pop("gloss")
                fixes.add("gloss")
            if pred["id"] == "null" and pred.get("gloss") and isinstance(e.get("frame"), dict):
                pred["id"] = None
                fixes.add("null")

        def check(data):
            try:
                AnalysisResultV4.model_validate(data)
            except ValidationError as err:
                for item in err.errors(include_input=False):
                    loc = item["loc"]
                    if (item["type"] != "string_too_long" or len(loc) != 1
                            or loc[0] not in {"EVENT_TITLE", "EVENT_BRIEF", "REASON", "IMPACT"}):
                        raise
                    fixes.add(loc[0])
            result = NewsShadowResult.model_validate(data)
            if not fixes or result.is_non_intelligence:
                raise ValueError("no eligible news recovery")
            validate_event_extraction(result.EVENT_EXTRACTION, registry)
            result._recovery_tag = "news_r1:" + ",".join(sorted(fixes))
            return result

        return bridge(candidate, check)
