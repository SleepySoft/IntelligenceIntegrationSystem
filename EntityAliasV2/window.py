"""单个领域窗口内的二次解析。仅使用首轮证据，不迭代传播猜测。"""
from collections import defaultdict
from functools import lru_cache
import re

from .normalize import normalize_name
from .types import normalize_entity_type


@lru_cache(maxsize=2)
def _converter(mode):
    from opencc import OpenCC
    return OpenCC(mode)


@lru_cache(maxsize=8192)
def _variants(name):
    if not re.search(r"[\u3400-\u9fff]", name):
        return {name}
    try:
        return {name, *(_converter(mode).convert(name) for mode in ("s2t", "t2s"))}
    except ImportError:
        return {name}


# 职务前必须是已知国家，且与原始国家码和首轮证据一致。
_COUNTRIES = {"美国": "US", "俄罗斯": "RU", "乌克兰": "UA", "中国": "CN",
              "法国": "FR", "英国": "GB", "德国": "DE", "日本": "JP",
              "韩国": "KR", "以色列": "IL", "菲律宾": "PH", "印度": "IN"}
_TITLE = re.compile(r"(" + "|".join(_COUNTRIES) + r")(?:副总统|总统|总理|首相|主席|外长)(.{2,})")


def complete_window(adapter, requests, hits):
    """返回新增的引用绑定。hits 中的人工、语境、V1 绑定不参与推断。"""
    anchors = defaultdict(set)
    countries = defaultdict(set)
    pending = []
    for key, req in requests.items():
        kind = normalize_entity_type(req.get("type"))
        if kind not in {"person", "organization", "geopolitical_entity", "location"}:
            continue
        country = str(req.get("country_code") or "").strip().upper()
        surface = normalize_name(req.get("surface"))
        if not surface:
            continue
        if country:
            countries[kind, surface].add(country)
        hit = hits.get(key)
        if hit:
            if hit.get("method") in ("v2_direct", "v2_trusted_external", "v2_contextual_person"):
                anchors[hit["target_id"]].add(country)
        else:
            pending.append((key, kind, country, surface))

    @lru_cache(None)
    def lookup(name, kind):
        return adapter.service.resolve(name, mention_type=kind)

    extra = {}
    for key, kind, country, surface in pending:
        name = surface
        titled = False
        if kind == "person" and (match := _TITLE.fullmatch(surface)):
            if lookup(surface, kind).status != "not_found":
                continue
            implied = _COUNTRIES[match[1]]
            if country and country != implied:
                continue
            country, name, titled = implied, match[2], True
        variants = _variants(name)
        choices = [lookup(v, kind) for v in sorted(variants)]
        ids = {c.entity_id for r in choices for c in r.candidates}
        if len(ids) != 1 or any(r.status == "type_conflict" for r in choices):
            continue
        target = next(iter(ids))
        # 繁简等价的直接名可独立验证。带职务和上下文别名仍须窗口内有首轮证据。
        direct = any(c.resolution == "direct" for r in choices for c in r.candidates)
        if target not in anchors:
            if titled or not direct or len(variants) == 1 or len(name) < 2:
                continue
            if not any(r.resolved for r in choices) and not adapter._trusted_external(
                    adapter.service.get_entity(target)):
                continue
        evidence = (anchors.get(target, set()) | {country}) - {""}
        for variant in variants:
            evidence.update(countries.get((kind, variant), ()))
        if len(evidence) > 1:
            continue
        candidate = next(r.candidates[0] for r in choices if r.candidates)
        # 简繁体等价于受信任的直接名称，不能将普通上下文别名直接放行。
        if not direct:
            if (kind != "person" or not adapter.policy.contextual_person_aliases
                    or not evidence or not (anchors[target] - {""})
                    or len(name) < adapter.policy.min_contextual_name_length
                    or not adapter._trusted_external(adapter.service.get_entity(target))):
                continue
            # 无国别的简称只接受较完整中文姓名、复合外文名，或有明确职务的称呼。
            if not titled and not (re.fullmatch(r"[\u3400-\u9fff]{3,}", name)
                                   or len(candidate.matched_name.split()) >= 2):
                continue
        extra[key] = dict(kind="global", target_id=target, name=candidate.canonical,
                          type=kind, status=candidate.entity_status,
                          method="v2_title" if titled else "v2_window")
    return extra
