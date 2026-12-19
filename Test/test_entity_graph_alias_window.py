from types import SimpleNamespace

import pytest
from flask import Flask

from EntityAlias.model import AliasError
from EntityAlias.web import EntityAliasWebService
from EntityAliasV2 import (EntityAliasV2Service, SQLiteAliasV2Store, EntityRegistryRouter,
                           EntityAliasV2ProductionAdapter)
from EntityAliasV2.management import AliasManagement
from EntityAliasV2.shadow import EntityAliasV2ShadowStore, EntityAliasV2ShadowExtension
from EntityResolution.service import EntityResolutionService, ResolutionScope
from Scripts.apply_reviewed_aliases import apply_reviews
from SituationViews.web import SituationViewsService


@pytest.fixture
def data():
    store = SQLiteAliasV2Store(":memory:")
    service = EntityAliasV2Service(store)
    entity = service.create_entity("唐纳德·特朗普", canonical_type="person",
        aliases=[dict(name="特朗普", resolution="context_required")], refs={"wikidata": "Q1"})
    router = EntityRegistryRouter(mode="prefer_v2", v2=EntityAliasV2ProductionAdapter(service))
    manual = {}
    scope = ResolutionScope(SimpleNamespace(resolve_many=lambda refs: dict(manual)), None)
    resolver = EntityResolutionService({"news": scope, "industry": scope}, entity_registry=router)
    yield service, AliasManagement(router), resolver, manual, entity["id"]
    store.close()


def ref(i, name="特朗普", country=None, domain="news", kind="person"):
    return dict(domain_name=domain, intelligence_uuid="a", local_entity_id=f"ENT{i}",
                surface=name, type=kind, country_code=country)


def test_window_requires_corroboration_without_cross_domain_or_manual_inference(data):
    _, _, resolver, manual, target = data
    anchor = ref(1, "唐纳德·特朗普", "US")
    assert not resolver.resolve_many([ref(2)])
    result = resolver.resolve_many([ref(2), anchor, ref(3, "美国总统特朗普"),
                                    ref(4, domain="industry"), ref(5, "美国总统特朗普", "FR")])
    assert result["news:a:ENT2"]["method"] == "v2_window"
    assert result["news:a:ENT3"]["target_id"] == target
    assert len(result) == 3
    assert "news:a:ENT2" not in resolver.resolve_many(
        [anchor, ref(2), ref(3, "唐纳德·特朗普", "CA")])
    manual["news:a:ENT2"] = dict(kind="contextual", target_id="ctx_override")
    assert resolver.resolve_many([anchor, ref(2)])["news:a:ENT2"]["target_id"] == "ctx_override"


def test_ambiguous_candidate_and_organization_metonym_abstain(data):
    service, _, resolver, _, _ = data
    service.create_entity("另一个人", canonical_type="person", status="verified",
                          aliases=[dict(name="特朗普")])
    service.create_entity("行政当局", canonical_type="organization", status="verified",
                          aliases=[dict(name="白宫", resolution="context_required", role="metonym")])
    hits = resolver.resolve_many([ref(1, "唐纳德·特朗普", "US"), ref(2),
                                 ref(3, "行政当局", "US", kind="organization"),
                                 ref(4, "白宫", "US", kind="organization")])
    assert set(hits) == {"news:a:ENT1", "news:a:ENT3"}


def test_management_and_graph_use_identical_targets(data):
    service, manager, resolver, _, target = data
    app = Flask(__name__)
    app.secret_key = "test"
    EntityAliasWebService(manager).mount_to_app(app)
    registry = SimpleNamespace(describe=lambda: [dict(name="news", is_default=True)])
    SituationViewsService(registry, entity_resolution_service=resolver,
                          entity_alias_service=manager).mount_to_app(app, url_prefix="/situation")
    client = app.test_client()
    with client.session_transaction() as session:
        session["username"] = "tester"
    for lang, text in [("en", "Names requiring context"), ("zh-CN", "需结合上下文判断的名称")]:
        page = client.get("/entity-alias/manage?lang=" + lang)
        assert page.headers["Content-Language"] == lang
        assert text in page.text
    base = "/situation/api/entity-resolution"
    assert client.get(base+"/global-search?q=特朗普").json["items"][0]["id"] == target
    item = client.get("/entity-alias/api/entities?q=特朗普").json["items"][0]
    assert item["contextual_names"] == ["特朗普"]
    assert client.put("/entity-alias/api/entities/"+target, json=dict(
        aliases=[], description="updated")).status_code == 200
    assert not resolver.resolve_many([ref(2)])
    r = client.post(base+"/fixed-aliases", json=dict(target_id=target, names=["特朗普"]))
    assert r.json["registered"] == ["特朗普"]
    assert resolver.resolve_many([ref(2)])["news:a:ENT2"]["target_id"] == target
    assert "唐纳德·特朗普" in manager.expand_for_field("特朗普", "PEOPLE")
    assert manager.expand_for_field("特朗普", "ORGANIZATION") == ["特朗普"]
    made = client.post(base+"/global-entities", json=dict(name="测试公司", type="organization"))
    assert made.status_code == 201
    assert service.get_entity(made.json["id"])["status"] == "verified"


def test_fixed_alias_conflict_and_review_rollback(data):
    service, manager, _, _, target = data
    service.create_entity("重名", canonical_type="person")
    with pytest.raises(AliasError):
        manager.register_fixed(target, ["新称", "重名"])
    assert not service.lookup_candidates("新称")
    conn = service.store._connection
    with pytest.raises(ValueError):
        apply_reviews(conn, [dict(qid="Q1", type="person", direct=["新称", "重名"])])
    assert not service.lookup_candidates("新称")
    changes = [dict(qid="Q1", type="person", direct=["新称"])]
    assert apply_reviews(conn, changes)
    assert not apply_reviews(conn, changes)


def test_negative_cache_and_type_guard(data):
    service = data[0]
    ledger = EntityAliasV2ShadowStore(":memory:")
    ledger.record_enrichment("甲", "organization", status="ambiguous")
    assert not ledger.should_enrich("甲", "organization")
    ledger._connection.execute("UPDATE enrichment_ledger SET updated_at='2020-01-01T00:00:00+00:00'")
    assert ledger.should_enrich("甲", "organization")
    suggester = SimpleNamespace(suggest=lambda *a, **k: [dict(qid="Q3", label="乙")],
                                prefill=lambda *a, **k: dict(canonical="乙", description="汽车公司"))
    ext = EntityAliasV2ShadowExtension(service, ledger, suggester=suggester)
    assert ext._enrich("乙", "product")[0] == "type_conflict"
    assert not service.lookup_candidates("乙")
    ledger.close()


def test_script_variants_need_direct_trust_and_unique_typed_target(data):
    service, _, resolver, _, _ = data
    entity = service.create_entity("美國國會", canonical_type="organization", refs={"wikidata": "Q2"})
    request = ref(1, "美国国会", kind="organization")
    assert resolver.resolve_many([request])["news:a:ENT1"]["target_id"] == entity["id"]
    service.create_entity("美国国会", canonical_type="organization")
    assert not resolver.resolve_many([request])


def test_editing_never_loses_newer_names(data):
    service, manager, _, _, target = data
    old = manager.get_entity(target)
    service.add_alias(target, "新别名", resolution="context_required")
    with pytest.raises(AliasError, match="刷新"):
        manager.update_entity(target, old)
    assert "新别名" in manager.get_entity(target)["contextual_names"]


def test_v2_reference_lookup_and_snapshot_use_global_identity():
    from unittest.mock import Mock
    from EntityResolution.store import MongoResolutionStore
    from SituationViews.snapshot import stable_short_ids

    targets = Mock()
    targets.find.return_value.limit.return_value = []
    store = MongoResolutionStore(global_resolutions=targets, contextual_resolutions=None,
                                 contextual_entities=None, audit=None)
    assert store.list_references("ent2_sample") == []
    targets.find.assert_called_once_with({"target_entity_id": "ent2_sample"}, {"_id": 0})
    assert stable_short_ids(["ent2_sample"])["ent2_sample"].startswith("E_")


def test_review_adds_missing_fact_once_and_keeps_manual_changes(data):
    service = data[0]
    conn = service.store._connection
    rows = [dict(qid="Q20", type="location", canonical="甲市", direct=["甲城"]),
            dict(local_key="乙机构", type="organization", canonical="乙机构"),
            dict(qid="Q30", type="organization", direct=["无创建声明"])]
    assert apply_reviews(conn, rows)
    assert not apply_reviews(conn, rows)
    assert service.resolve("甲城", mention_type="location").resolved.canonical == "甲市"
    assert not service.lookup_candidates("无创建声明")
    uid = service.resolve("乙机构", mention_type="organization").resolved.entity_id
    service.add_alias(uid, "乙机构新名")
    service.set_canonical(uid, "乙机构新名")
    assert not apply_reviews(conn, rows)
    assert service.get_entity(uid)["canonical"] == "乙机构新名"
    with pytest.raises(ValueError):
        apply_reviews(conn, [dict(qid="Q80", type="location", canonical="甲城")])
    assert not service.store.find_by_ref("wikidata", "Q80")


def test_review_rejects_string_instead_of_name_list(data):
    service = data[0]
    with pytest.raises(ValueError, match="名称数组"):
        apply_reviews(service.store._connection, [
            dict(qid="Q90", canonical="甲公司", type="organization", direct="错误输入")])
    assert not service.store.find_by_ref("wikidata", "Q90")
