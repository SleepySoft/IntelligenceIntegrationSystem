"""态势图和别名管理共用 V2 事实库。V1 旧 ID 保留原存储及编辑路径。"""
from dataclasses import replace
from functools import wraps

from EntityAlias.model import AliasError
from .model import AliasV2Error
from .normalize import normalize_name
from .types import normalize_entity_type


def _errors(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except AliasV2Error as exc:
            raise AliasError(str(exc), exc.code) from exc
    return call


def _view(record):
    names = record["names"]
    return {**record, "lang": record["canonical_lang"], "type": record["canonical_type"],
            "aliases": [n for n in names if n["kind"] == "alias" and n["resolution"] == "direct"],
            "contextual_names": [n["name"] for n in names if n["resolution"] == "context_required"],
            "localized": {n["lang"]: n["name"] for n in names if n["kind"] == "localized"}}


class AliasManagement:
    def __init__(self, router):
        self.adapter = router.v2
        self.service = router.v2.service
        self.legacy = router.legacy if router.mode == "prefer_v2" else None

    def expand_for_field(self, name, field):
        kinds = {"PEOPLE": ("person",), "ORGANIZATION": ("organization",),
                 "LOCATION": ("geopolitical_entity", "location")}[field]
        hits = [hit for kind in kinds if (hit := self.adapter.resolve_reference(
            {"surface": name, "type": kind}))]
        if len(hits) != 1:
            return self.legacy.expand_names(name) if self.legacy and not hits else [name]
        uid = hits[0]["entity_id"]
        names = {name}
        for item in self.service.get_entity(uid)["names"]:
            if item["resolution"] != "direct":
                continue
            choices = {c.entity_id for kind in kinds for c in self.service.lookup_candidates(
                item["name"], mention_type=kind)}
            if choices == {uid}:
                names.add(item["name"])
        return sorted(names)

    def status(self):
        old = self.legacy.status() if self.legacy else dict(
            entities=0, names_indexed=0, vector_available=False, data_files=[])
        return {**old, "entities": old["entities"] + self.service.store.count_entities(),
                "names_indexed": old["names_indexed"] + self.service.store.count_names(),
                "data_files": [*old["data_files"], "entities.db"]}

    def get_entity(self, entity_id):
        record = self.service.get_entity(entity_id)
        if record:
            return _view(record)
        return self.legacy.get_entity(entity_id) if self.legacy else None

    def list_entities(self, *, type=None, q="", limit=100, offset=0):
        limit, offset = min(1000, max(0, limit)), max(0, offset)
        total, rows = self.service.store.search(
            normalize_name(q), normalize_entity_type(type) if type else None, limit, offset
        ) if not type or normalize_entity_type(type) else (0, [])
        items = [_view(r.to_dict()) for r in rows]
        if self.legacy:
            old = self.legacy.list_entities(type=type, q=q, limit=limit-len(items),
                                            offset=max(0, offset-total))
            total += old["total"]
            items.extend(old["items"])
        return dict(items=items, total=total, offset=offset, limit=limit)

    def resolve(self, name, *, lang=""):
        # 无类型 API 只接受没有歧义的直接名。上下文候选仅供人工挑选。
        candidates = self.service.lookup_candidates(name, lang=lang)
        if len(candidates) == 1 and candidates[0].resolution == "direct":
            c = candidates[0]
            hit = self.adapter.resolve_reference(dict(surface=name, type=c.canonical_type))
            if hit:
                return {**self.get_entity(c.entity_id), **hit, "canonical": c.canonical,
                        "matched_name": c.matched_name, "display": c.display, "match": "exact"}
        return self.legacy.resolve(name, lang=lang) if self.legacy else None

    def lookup(self, name, *, limit=5, **options):
        limit = max(1, min(limit, 100))
        exact = self.resolve(name)
        items = []
        seen = {exact["entity_id"]} if exact else set()
        for candidate in self.service.lookup_candidates(name):
            if candidate.entity_id not in seen:
                items.append(dict(self.get_entity(candidate.entity_id), entity_id=candidate.entity_id,
                                  source=candidate.resolution, score=1.0, matched_name=candidate.matched_name))
                seen.add(candidate.entity_id)
        if len(items) < limit and normalize_name(name):
            for item in self.list_entities(q=name, limit=limit)["items"]:
                if item["id"] not in seen:
                    items.append(dict(item, entity_id=item["id"], source="partial", score=None))
                    seen.add(item["id"])
        if self.legacy and not exact and len(items) < limit:
            items.extend(c for c in self.legacy.lookup(name, limit=limit, **options)["candidates"]
                         if c["entity_id"] not in seen)
        return dict(name=name, found=bool(exact), exact=exact, candidates=items[:limit])

    def resolve_batch(self, names, **options):
        return [dict(name=n, found=bool(hit), **(hit or {}))
                for n in names for hit in [self.resolve(n, **options)]]

    def lookup_batch(self, names, **options):
        return [self.lookup(n, **options) for n in names]

    def suggest(self, name, *, lang="zh", limit=5, online=True):
        local = self.lookup(name, limit=limit)
        remote = []
        if online and not local["found"] and self.legacy and self.legacy.suggester:
            remote = self.legacy.suggester.suggest(name, lang=lang, limit=limit)
        return dict(name=name, local=local, wikidata=remote)

    def register_from_wikidata(self, *args, **kwargs):
        if not self.legacy:
            raise AliasError("未启用在线建议")
        return self.legacy.register_from_wikidata(*args, **kwargs)

    def rebuild_vector(self):
        return self.legacy.rebuild_vector() if self.legacy else 0

    def _check(self, name, kind, uid=None):
        if any(c.entity_id != uid for c in self.service.lookup_candidates(name, mention_type=kind)):
            raise AliasError(f"名称 {name!r} 已属于其它同类型实体", "conflict")

    @_errors
    def create_entity(self, canonical, *, type="other", lang="zh", aliases=None, **kwargs):
        kind = normalize_entity_type(type)
        if not kind and self.legacy:
            return self.legacy.create_entity(canonical, type=type, lang=lang, aliases=aliases, **kwargs)
        kind = kind or "other_object"
        if not isinstance(aliases or [], list) or any(not isinstance(a, dict) or not a.get("name") for a in aliases or []):
            raise AliasError("别名格式无效")
        self._check(canonical, kind)
        for alias in aliases or []:
            self._check(alias["name"], kind)
        return _view(self.service.create_entity(
            canonical, canonical_type=kind, canonical_lang=lang, aliases=aliases or [], **kwargs))

    @_errors
    def register_fixed(self, uid, names, lang=""):
        """一次提交整个列表。明确登记时才把 context_required 提升为 direct。"""
        entity = self.service._entity(uid)
        indexed = {n.normalized_name: n for n in entity.names}
        added, existing = [], []
        for name in names:
            self._check(name, entity.canonical_type, uid)
            key = normalize_name(name)
            old = indexed.get(key)
            if old and old.resolution == "direct":
                existing.append(name)
                continue
            indexed[key] = (replace(old, resolution="direct") if old else
                            self.service._name(name, kind="alias", lang=lang))
            added.append(name)
        if added:
            self.service._replace(entity, names=tuple(indexed.values()))
        return dict(target_id=uid, registered=added, already_registered=existing)

    @_errors
    def update_entity(self, entity_id, fields):
        if self.legacy and not self.service.get_entity(entity_id):
            return self.legacy.update_entity(entity_id, fields)
        entity = self.service._entity(entity_id)
        if fields.get("updated_at") and fields["updated_at"] != entity.updated_at:
            raise AliasError("实体已更新，请刷新后重试", "conflict")
        kind = self.service._canonical_type(fields.get("type") or entity.canonical_type)
        names = list(entity.names)
        if "aliases" in fields:
            if not isinstance(fields["aliases"], list) or any(
                    not isinstance(a, dict) or not a.get("name") for a in fields["aliases"]):
                raise AliasError("别名格式无效")
            fixed = [self.service._name(a["name"], kind="alias", lang=a.get("lang"),
                                        role=a.get("role")) for a in fields["aliases"]]
            keys = {n.normalized_name for n in fixed}
            names = [n for n in names if n.kind != "alias" or (
                n.resolution == "context_required" and n.normalized_name not in keys)] + fixed
            for n in fixed:
                self._check(n.name, kind, entity_id)
        if "lang" in fields:
            names = [replace(n, lang=str(fields["lang"]).strip().casefold())
                     if n.kind == "canonical" else n for n in names]
        return _view(self.service._replace(
            entity, names=tuple(names), canonical_type=kind,
            status=self.service._status(fields.get("status", entity.status)),
            description=str(fields.get("description", entity.description) or "").strip()).to_dict())

    def delete_entity(self, entity_id):
        return self.service.delete_entity(entity_id) or bool(self.legacy and self.legacy.delete_entity(entity_id))

    def add_alias(self, entity_id, name, lang=""):
        if self.legacy and not self.service.get_entity(entity_id):
            return self.legacy.add_alias(entity_id, name, lang)
        self.register_fixed(entity_id, [name], lang)
        return self.get_entity(entity_id)

    @_errors
    def remove_alias(self, entity_id, name):
        if self.legacy and not self.service.get_entity(entity_id):
            return self.legacy.remove_alias(entity_id, name)
        return _view(self.service.remove_name(entity_id, name))

    @_errors
    def set_canonical(self, entity_id, name):
        if self.legacy and not self.service.get_entity(entity_id):
            return self.legacy.set_canonical(entity_id, name)
        return _view(self.service.set_canonical(entity_id, name))
