from tenacity import wait_none
from datetime import datetime, timedelta, timezone
from uuid import UUID

from ServiceComponent.adapters import EventV4PipelinePorts
from ServiceComponent.analysis_stats import AnalysisStatsRecorder
from ServiceComponent.IntelligenceHubDefines_v4 import validate_analysis_result_v4
from ServiceComponent.IntelligenceScoringEngine import IntelligenceScoringEngine
from ServiceComponent.manual_debug_analysis import MANUAL_TEST_SOURCE
from ServiceComponent.intelligence_contracts import (
    APPENDIX_FIELD,
    APPENDIX_PROMPT_VERSION,
    APPENDIX_RETRY_FIRST_FAILED_AT,
    APPENDIX_RETRY_LEVEL,
    APPENDIX_RETRY_NEXT_AT,
)
from ServiceComponent.prompt_protocols import PromptCatalog, PromptProtocol
from ServiceComponent.pipeline import ARCHIVE_REQUESTED
from ServiceComponent.runtime import HubEvent


class FakeStorage:
    def __init__(self):
        self.inserted = []
        self.updated = []
        self.audit = FakeAuditDb()

    def insert(self, value):
        self.inserted.append(value)

    def update(self, query, update):
        self.updated.append((query, update))

    @property
    def collection(self):
        return self

    @property
    def db(self):
        return self.audit

    def find_one(self, query, projection=None):
        del projection
        return next((item for item in self.inserted
                     if all(item.get(key) == value for key, value in query.items())), None)


class FakeAuditCollection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        self.docs.append(doc)


class FakeAuditDb:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, FakeAuditCollection())


class FakeContext:
    name = "news"
    prompt_table = {40: "v4 prompt"}
    scoring_config = None
    ai_client_group = None

    def __init__(self):
        self.mongo_db_cache = FakeStorage()
        self.cache_query_engine = None
        self.stats = {"archived": 0, "dropped": 0, "error": 0}

    def collection_name(self, suffix):
        return f"intelligence_{suffix}"


class FakeRegistry:
    def __init__(self, context):
        self.context = context

    def resolve(self, name):
        return self.context if name == "news" else None

    def refresh_prompts(self, context):
        return context.prompt_table


class FakeClient:
    name = "fake-client"

    def get_api_base_url(self):
        return "fake://ai"

    def get_current_model(self):
        return "fake-v4"


class FakeClientManager:
    def __init__(self):
        self.client = FakeClient()
        self.released = []
        self.requests = []
        self.feedback = []

    def wait_for_available_client(self, user, **kwargs):
        self.requests.append(kwargs)
        return self.client

    def release_client(self, client):
        self.released.append(client)

    def report_client_feedback(self, client, request_id, *, valid, labels=None):
        self.feedback.append({
            "client": client.name,
            "request_id": request_id,
            "valid": valid,
            "labels": labels or {},
        })

    def get_scheduling_capacity(self, target_group_id=None, **kwargs):
        return 1


class FakeFailureRecorder:
    def __init__(self):
        self.records = []

    def record(self, **kwargs):
        self.records.append(kwargs)


class FakeArchiveRepository:
    def __init__(self):
        self.archives = []
        self.events = []
        self.low_values = []
        self.existing_sources = set()
        self.existing_ids = set()

    def contains_source(self, informant):
        return informant in self.existing_sources

    def contains_id(self, intelligence_uuid):
        return intelligence_uuid in self.existing_ids

    def save_low_value(self, record):
        self.low_values.append(record)

    def commit(self, record, events):
        self.archives.append(record)
        self.events.extend(events)


class FakeScorer:
    def calculate_v4(self, analysis):
        return 6.5


def _original():
    return {
        "UUID": "30eb0459-998d-486f-8eac-470b9dfd98ec",
        "token": "collector",
        "title": "A军袭击B设施",
        "content": "A军对B设施发动袭击。",
        "informant": "https://example.test/v4",
    }


def _valuable():
    return {
        "TAXONOMY": "政治与安全", "SUB_CATEGORY": ["国防军事"],
        "EVENT_TITLE": "A军袭击B设施", "EVENT_BRIEF": "A军袭击B设施。", "EVENT_TEXT": "A军对B设施发动袭击。",
        "IMPACT": "造成安全影响。", "REASON": "存在明确军事行动。", "TIPS": "",
        "RATE": {"影响广度": 4, "影响深度": 5, "新颖性与异常性": 6, "演化与连锁潜力": 5, "舆情及认知影响": 3, "可行动性": 6},
        "EVENT_EXTRACTION": {
            "schema_version": "event-extraction/1.0", "primary_event_id": "E1",
            "entities": [
                {"id": "ENT1", "name": "A军", "type": "organization"},
                {"id": "ENT2", "name": "B设施", "type": "facility"},
            ],
            "events": [{
                "id": "E1",
                "core": {
                    "frame": {"dynamics": "process", "topology": "targeted", "agency": "agentive"},
                    "predicate": {"id": "attack", "surface": "袭击"},
                    "roles": {"actor": ["ENT1"], "target": ["ENT2"]},
                },
            }],
        },
    }


def _ports_for_intake(context=None):
    context = context or FakeContext()
    return EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    ), context


def test_v4_intake_assigns_and_persists_uuid_for_invalid_input():
    ports, context = _ports_for_intake()
    submitted = _original()
    submitted["UUID"] = "not-a-uuid"

    result = ports.accept(HubEvent("intake.received", submitted, "news"))

    assert result.accepted
    assigned = result.payload["UUID"]
    assert str(UUID(assigned)) == assigned
    assert assigned != submitted["UUID"]
    assert context.mongo_db_cache.inserted[0]["UUID"] == assigned


def test_v4_intake_deduplicates_by_informant_not_uuid():
    ports, context = _ports_for_intake()
    first = ports.accept(HubEvent("intake.received", _original(), "news"))
    repeated_source = _original()
    repeated_source["UUID"] = "a98f33b1-10a5-499a-85ac-eb3c773d2198"

    second = ports.accept(HubEvent("intake.received", repeated_source, "news"))

    assert first.accepted
    assert not second.accepted
    assert second.reason == "collected_data_duplicated"
    assert len(context.mongo_db_cache.inserted) == 1
    # 拒绝审计：重复提交写入 intake_rejected 集合，不影响 cache 队列。
    audit_docs = context.mongo_db_cache.db["intelligence_intake_rejected"].docs
    assert len(audit_docs) == 1
    assert audit_docs[0]["reason"] == "collected_data_duplicated"
    assert audit_docs[0]["informant"] == repeated_source["informant"]


def test_v4_intake_rejects_blank_informant():
    ports, context = _ports_for_intake()
    submitted = _original()
    submitted["informant"] = "   "

    result = ports.accept(HubEvent("intake.received", submitted, "news"))

    assert not result.accepted
    assert not context.mongo_db_cache.inserted
    # 校验失败同样落审计记录。
    audit_docs = context.mongo_db_cache.db["intelligence_intake_rejected"].docs
    assert len(audit_docs) == 1
    assert audit_docs[0]["reason"].startswith("validation_error:")


def test_v4_adapter_retries_validation_with_compact_feedback_then_archives():
    prompts = []

    def analyzer(client, prompt, original, record_meta=None):
        prompts.append(prompt)
        result = {"TAXONOMY": "政治与安全"} if len(prompts) == 1 else _valuable()
        result["_ai_client_meta"] = {"request_id": f"request-{len(prompts)}"}
        return result

    context = FakeContext()
    repository = FakeArchiveRepository()
    manager = FakeClientManager()
    failure_recorder = FakeFailureRecorder()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), manager,
        archive_repository=repository,
        prompt_table={41: "v41 prompt"},
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
        failure_recorder=failure_recorder,
    )
    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    assert len(prompts) == 2
    assert prompts[0] == "v41 prompt"
    assert "上一次输出的修正要求" in prompts[1]
    assert len(manager.released) == 2
    assert manager.requests[0]["estimated_input_tokens"] > 0
    assert manager.requests[0]["max_tokens"] == 8192
    # 差异化路由：结构/语义校验失败优先同客户端纠错（按名定向），不再立刻避让
    assert manager.requests[1].get("target_client_name") == "fake-client"
    assert [item["valid"] for item in manager.feedback] == [False, True]
    assert [item["request_id"] for item in manager.feedback] == ["request-1", "request-2"]
    runtime_stats = ports.statistics
    timing_stats = {
        "last_call_ms": runtime_stats.pop("last_call_ms"),
        "call_ms_total": runtime_stats.pop("call_ms_total"),
    }
    assert runtime_stats == {
        "waiting_client": 0,
        "ai_running": 0,
        "validation_running": 0,
        "attempts": 2,
        "responses": 2,
        "retries": 1,
        "validated": 1,
        "failed": 0,
        "call_errors": 0,
        "api_errors": 0,
        "validation_errors": 1,
    }
    assert timing_stats["last_call_ms"] >= 0
    assert timing_stats["call_ms_total"] >= timing_stats["last_call_ms"]
    assert len(failure_recorder.records) == 1
    assert failure_recorder.records[0]["category"] == "validation"
    assert failure_recorder.records[0]["attempt"] == 1
    assert failure_recorder.records[0]["raw_response"] == {"TAXONOMY": "政治与安全"}

    archived = ports.archive(HubEvent(ARCHIVE_REQUESTED, analyzed.payload, "news"))
    assert archived.accepted
    assert len(repository.archives) == 1
    assert len(repository.events) == 1
    assert repository.archives[0].APPENDIX["__TOTAL_SCORE__"] == 6.5
    assert context.stats["archived"] == 1
    assert context.mongo_db_cache.updated[-1] == (
        {"UUID": _original()["UUID"]},
        {"APPENDIX.__ARCHIVED__": "A"},
    )


def test_v4_postprocess_preserves_original_entity_names_for_non_destructive_resolution():
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
        entity_name_normalizer=lambda name: {"A军": "甲军"}.get(name),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    archive = analyzed.payload.archive
    assert [entity.name for entity in archive.EVENT_EXTRACTION.entities] == [
        "A军", "B设施"]
    assert archive.ORGANIZATION == ["A军"]


def test_v4_postprocess_keeps_original_name_when_normalizer_fails():
    def broken_normalizer(name):
        if name == "A军":
            raise RuntimeError("alias service unavailable")
        return None

    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
        entity_name_normalizer=broken_normalizer,
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    assert [entity.name for entity in
            analyzed.payload.archive.EVENT_EXTRACTION.entities] == ["A军", "B设施"]
    assert ports.statistics["validation_errors"] == 0


def test_v4_adapter_deprioritizes_api_failed_client_on_retry():
    responses = [
        {"error": "local_rate_limit", "error_type": "recoverable"},
        _valuable(),
    ]
    manager = FakeClientManager()
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: responses.pop(0),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    assert manager.requests[0]["avoid_client_names"] == set()
    assert manager.requests[1]["avoid_client_names"] == {"fake-client"}


def test_v4_generic_http_400_retries_instead_of_marking_sensitive():
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: {
            "error": "unified_api_error",
            "api_error_code": "HTTP_400",
            "api_error_type": "BAD_REQUEST",
        },
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert not result.accepted
    assert result.reason.startswith("analysis_r1:")
    assert context.mongo_db_cache.updated[-1][1]["$set"]["APPENDIX.__ARCHIVED__"] == "R"


def test_v4_explicit_content_safety_rejection_is_marked_sensitive():
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: {
            "error": "unified_api_error",
            "api_error_code": "CONTENT_SAFETY",
            "api_error_type": "BAD_REQUEST",
        },
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert not result.accepted
    assert result.reason.startswith("analysis_failed:")
    assert context.mongo_db_cache.updated[-1][1]["APPENDIX.__ARCHIVED__"] == "S"


def test_v4_analysis_uses_three_persistent_retry_rounds_before_terminal_error():
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: (_ for _ in ()).throw(RuntimeError("network down")),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    first_failed_at = None

    for expected_level in (1, 2, 3):
        result = ports.analyze(HubEvent("analysis.requested", original, "news"))
        assert not result.accepted
        assert result.reason.startswith(f"analysis_r{expected_level}:")
        update = context.mongo_db_cache.updated[-1][1]["$set"]
        assert update["APPENDIX.__ARCHIVED__"] == "R"
        assert update[f"APPENDIX.{APPENDIX_RETRY_LEVEL}"] == expected_level
        if first_failed_at is None:
            first_failed_at = update[f"APPENDIX.{APPENDIX_RETRY_FIRST_FAILED_AT}"]
        original[APPENDIX_FIELD] = {
            APPENDIX_RETRY_LEVEL: expected_level,
            APPENDIX_RETRY_FIRST_FAILED_AT: first_failed_at,
            APPENDIX_RETRY_NEXT_AT: update[f"APPENDIX.{APPENDIX_RETRY_NEXT_AT}"],
        }

    assert original[APPENDIX_FIELD][APPENDIX_RETRY_NEXT_AT] == (
        first_failed_at + ports.PERSISTENT_RETRY_OFFSETS[3])
    assert original[APPENDIX_FIELD][APPENDIX_RETRY_NEXT_AT] - first_failed_at == (
        datetime(2026, 1, 3, tzinfo=timezone.utc)
        - datetime(2026, 1, 1, tzinfo=timezone.utc))

    terminal = ports.analyze(HubEvent("analysis.requested", original, "news"))
    assert not terminal.accepted
    assert terminal.reason.startswith("analysis_e:")
    terminal_update = context.mongo_db_cache.updated[-1][1]
    assert terminal_update["$set"]["APPENDIX.__ARCHIVED__"] == "E"
    assert terminal_update["$set"][f"APPENDIX.{APPENDIX_RETRY_LEVEL}"] == 3


def test_v4_persistent_retry_reuses_first_prompt_assignment(monkeypatch):
    context = FakeContext()
    catalog = PromptCatalog()
    catalog.register_protocol(PromptProtocol("full", validate_analysis_result_v4))
    catalog.register_prompt(41, "prompt 41", protocol="full", sampling=True)
    catalog.register_prompt(77, "prompt 77", protocol="full", sampling=True)
    seen_versions = []

    def fail(*_args, record_meta=None, **_kwargs):
        seen_versions.append(record_meta["prompt_version"])
        raise RuntimeError("network down")

    monkeypatch.setattr(
        "ServiceComponent.adapters.event_v4_pipeline.random.choice",
        lambda _versions: 41,
    )
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(), prompt_catalog=catalog,
        analyzer=fail, scorer_factory=lambda _: FakeScorer(), retry_wait=wait_none(),
    )
    original = _original()

    first = ports.analyze(HubEvent("analysis.requested", original, "news"))

    assert not first.accepted
    assert seen_versions == [41, 41, 41]
    assert context.mongo_db_cache.updated[0] == (
        {"UUID": original["UUID"]},
        {f"APPENDIX.{APPENDIX_PROMPT_VERSION}": 41},
    )
    retry_update = context.mongo_db_cache.updated[-1][1]["$set"]
    original[APPENDIX_FIELD] = {
        APPENDIX_PROMPT_VERSION: 41,
        APPENDIX_RETRY_LEVEL: retry_update[f"APPENDIX.{APPENDIX_RETRY_LEVEL}"],
        APPENDIX_RETRY_FIRST_FAILED_AT:
            retry_update[f"APPENDIX.{APPENDIX_RETRY_FIRST_FAILED_AT}"],
        APPENDIX_RETRY_NEXT_AT: retry_update[f"APPENDIX.{APPENDIX_RETRY_NEXT_AT}"],
    }

    def must_not_resample(_versions):
        raise AssertionError("持久化重试不应重新抽取 Prompt")

    monkeypatch.setattr(
        "ServiceComponent.adapters.event_v4_pipeline.random.choice", must_not_resample)
    second = ports.analyze(HubEvent("analysis.requested", original, "news"))

    assert not second.accepted
    assert seen_versions == [41, 41, 41, 41, 41, 41]


def test_v4_unavailable_persistent_assignment_is_migrated_to_v55():
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(), retry_wait=wait_none(),
    )
    original = _original()
    original[APPENDIX_FIELD] = {APPENDIX_PROMPT_VERSION: 51}

    assert ports._persistent_prompt_version(context, original) == 55
    assert original[APPENDIX_FIELD][APPENDIX_PROMPT_VERSION] == 55
    assert context.mongo_db_cache.updated[-1][1][
        f"APPENDIX.{APPENDIX_PROMPT_VERSION}"] == 55


def test_v4_archive_failure_continues_existing_persistent_retry_round():
    class FailingArchiveRepository(FakeArchiveRepository):
        def commit(self, record, events):
            raise RuntimeError("mongodb temporarily unavailable")

    context = FakeContext()
    repository = FailingArchiveRepository()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(), archive_repository=repository,
        prompt_table={41: "v41 prompt"}, analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(), retry_wait=wait_none())
    original = _original()
    original[APPENDIX_FIELD] = {
        APPENDIX_RETRY_LEVEL: 1,
        APPENDIX_RETRY_FIRST_FAILED_AT: datetime.now(timezone.utc),
    }

    analyzed = ports.analyze(HubEvent("analysis.requested", original, "news"))
    archived = ports.archive(HubEvent(ARCHIVE_REQUESTED, analyzed.payload, "news"))

    assert not archived.accepted
    assert archived.reason.startswith("archive_r2:")
    update = context.mongo_db_cache.updated[-1][1]["$set"]
    assert update["APPENDIX.__ARCHIVED__"] == "R"
    assert update[f"APPENDIX.{APPENDIX_RETRY_LEVEL}"] == 2
    assert APPENDIX_FIELD not in analyzed.payload.archive.APPENDIX["RAW_DATA"]


def test_v4_adapter_removes_conversation_record_file_before_validation():
    response = _valuable()
    response["record_file"] = "analysis/internal-record.txt"
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: response,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert result.accepted
    assert ports.statistics["attempts"] == 1
    assert ports.statistics["validation_errors"] == 0


def test_v4_adapter_resolves_repository_from_subsystem_context():
    context = FakeContext()
    repository = FakeArchiveRepository()
    context.event_v4_archive_repository = repository
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    archived = ports.archive(HubEvent(ARCHIVE_REQUESTED, analyzed.payload, "news"))

    assert analyzed.accepted
    assert archived.accepted
    assert len(repository.archives) == 1


def test_v4_analysis_deduplicates_archived_records_by_source_url():
    context = FakeContext()
    repository = FakeArchiveRepository()
    repository.existing_sources.add(_original()["informant"])
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert not result.accepted
    assert result.reason == "already_archived"
    assert context.mongo_db_cache.updated[-1] == (
        {"UUID": _original()["UUID"]},
        {"APPENDIX.__ARCHIVED__": "U"},
    )


def test_v4_analysis_reassigns_internal_uuid_collision_for_another_source():
    context = FakeContext()
    repository = FakeArchiveRepository()
    original_id = UUID(_original()["UUID"])
    repository.existing_ids.add(original_id)
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert result.accepted
    assert UUID(result.payload.archive.UUID) != original_id
    assert context.mongo_db_cache.updated[-2] == (
        {"UUID": str(original_id)},
        {"UUID": result.payload.archive.UUID},
    )
    assert context.mongo_db_cache.updated[-1] == (
        {"UUID": result.payload.archive.UUID},
        {f"APPENDIX.{APPENDIX_PROMPT_VERSION}": 41},
    )


def test_v4_adapter_stores_non_intelligence_envelope_without_events():
    context = FakeContext()
    repository = FakeArchiveRepository()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        analyzer=lambda *_, **__: {
            "TAXONOMY": "NonIntelligence", "SUB_CATEGORY": [],
            "NON_INTELLIGENCE_REASON": "advertising_or_promotion",
            "REASON": "广告内容", "RATE": {},
        },
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    assert not result.accepted
    assert result.reason == "non_intelligence"
    assert len(repository.low_values) == 1
    assert not repository.events
    assert context.stats["dropped"] == 1
    assert context.mongo_db_cache.updated[-1] == (
        {"UUID": _original()["UUID"]},
        {"APPENDIX.__ARCHIVED__": "D"},
    )


def test_v4_scorer_reads_nested_rate_with_chinese_aliases():
    analysis = validate_analysis_result_v4(_valuable())
    assert IntelligenceScoringEngine().calculate_v4(analysis) == 5.9


def test_v4_validation_reports_only_the_selected_result_kind():
    invalid = _valuable()
    invalid["record_file"] = "internal.txt"

    try:
        validate_analysis_result_v4(invalid)
    except Exception as exc:
        locations = [tuple(item["loc"]) for item in exc.errors(include_url=False)]
    else:
        raise AssertionError("validation should fail")

    assert ("record_file",) in locations


def test_v4_transient_analysis_returns_events_without_archive_writes():
    context = FakeContext()
    repository = FakeArchiveRepository()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    original["source"] = MANUAL_TEST_SOURCE

    result = ports.analyze_transient(
        HubEvent("debug.analysis.requested", original, "news"))

    assert result.accepted
    assert result.metadata["transient"] is True
    assert result.payload["events"][0]["local_event_id"] == "E1"
    assert not repository.archives
    assert not repository.events
    assert not repository.low_values
    assert not context.mongo_db_cache.updated


def test_v4_transient_analysis_does_not_require_archive_repository():
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    original["source"] = MANUAL_TEST_SOURCE

    result = ports.analyze_transient(
        HubEvent("debug.analysis.requested", original, "news"))

    assert result.accepted
    assert result.payload["events"][0]["local_event_id"] == "E1"


def test_v4_transient_non_intelligence_is_not_saved():
    context = FakeContext()
    repository = FakeArchiveRepository()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        analyzer=lambda *_, **__: {
            "TAXONOMY": "NonIntelligence", "SUB_CATEGORY": [],
            "NON_INTELLIGENCE_REASON": "advertising_or_promotion",
            "REASON": "测试广告", "RATE": {},
        },
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    original["source"] = MANUAL_TEST_SOURCE

    result = ports.analyze_transient(
        HubEvent("debug.analysis.requested", original, "news"))

    assert result.accepted
    assert result.metadata["low_value"] is True
    assert result.payload["TAXONOMY"] == "NonIntelligence"
    assert not repository.low_values


def test_v4_transient_analysis_uses_selected_prompt_override_with_normal_validation():
    context = FakeContext()
    repository = FakeArchiveRepository()
    prompts = []

    def analyzer(client, prompt, original, record_meta=None):
        prompts.append(prompt)
        payload = _valuable_core_subset()
        payload["RATE"] = {
            "影响广度": "local", "影响深度": "material",
            "新颖性与异常性": "uncommon", "演化与连锁潜力": "contained",
            "舆情及认知影响": "visible", "可行动性": "monitorable",
        }
        return payload

    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    original.update({
        "source": MANUAL_TEST_SOURCE,
        "prompt": "V4 覆盖版 {{CONTENT}} Prompt",
        "temp_data": {
            "manual_debug": {"prompt_version": 48, "prompt_overridden": True}
        },
    })

    result = ports.analyze_transient(
        HubEvent("debug.analysis.requested", original, "news"))

    assert result.accepted
    assert prompts == ["V4 覆盖版 {{CONTENT}} Prompt"]
    assert result.payload["debug_prompt"] == {"version": 48, "overridden": True}


def _valuable_core_subset():
    """核心子集协议（v42）的 AI 输出：无 ID、无 frame、实体内联。"""
    result = _valuable()
    result["EVENT_EXTRACTION"] = {
        "events": [{
            "is_primary": True,
            "predicate": {"id": "attack", "surface": "袭击"},
            "roles": {
                "actor": [{"name": "A军", "type": "organization"}],
                "target": [{"name": "B设施", "type": "facility"}],
            },
        }],
    }
    return result


def test_v4_adapter_completes_core_subset_before_archiving():
    context = FakeContext()
    repository = FakeArchiveRepository()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=repository,
        prompt_table={42: "core subset prompt"},
        extraction_modes={42: "core_subset"},
        analyzer=lambda *_, **__: _valuable_core_subset(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    extraction = analyzed.payload.archive.EVENT_EXTRACTION
    assert extraction.schema_version == "event-extraction/1.0"
    assert extraction.primary_event_id == "E1"
    assert [entity.id for entity in extraction.entities] == ["ENT1", "ENT2"]
    assert extraction.events[0].core.roles == {"actor": ["ENT1"], "target": ["ENT2"]}
    archived = ports.archive(HubEvent(ARCHIVE_REQUESTED, analyzed.payload, "news"))
    assert archived.accepted
    assert repository.archives[0].APPENDIX["__PROMPT_VERSION__"] == 42
    assert len(repository.events) == 1


def test_v4_adapter_core_subset_validation_failure_retries_with_feedback():
    prompts = []

    def analyzer(client, prompt, original, record_meta=None):
        prompts.append(prompt)
        if len(prompts) == 1:
            # 已登记谓词不得携带 frame，桥接层拒绝后重试。
            bad = _valuable_core_subset()
            bad["EVENT_EXTRACTION"]["events"][0]["frame"] = {
                "dynamics": "process", "topology": "targeted", "agency": "agentive",
            }
            return bad
        return _valuable_core_subset()

    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={42: "core subset prompt"},
        extraction_modes={42: "core_subset"},
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    assert len(prompts) == 2
    assert "上一次输出的修正要求" in prompts[1]
    assert ports.statistics["validation_errors"] == 1


def test_v4_debug_prompt_catalog_exposes_news_versions_but_samples_v55_only():
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    table = ports.get_transient_prompt_table("news")

    assert set(table) == {48, 54, 55}
    assert "核心子集" in table[48]
    assert list(ports._prompt_table) == [55]


class FakeShadowRecorder:
    def __init__(self):
        self.records = []

    def record(self, **kwargs):
        self.records.append(kwargs)
        return f"shadow-{len(self.records)}"


def _run_queued_shadow(ports, analyzed):
    task = analyzed.metadata.get("shadow_task")
    if task is not None:
        ports.run_shadow(HubEvent("analysis.shadow.requested", task, task.domain_name))


def _ports_with_shadow(analyzer, shadow_recorder, shadow_sample_rate=1.0,
                       client_manager=None):
    return EventV4PipelinePorts(
        FakeRegistry(FakeContext()),
        client_manager or RotatingClientManager(["fake-v4", "fake-v4"]),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "full prompt"},
        extra_prompt_versions={42: "shadow prompt"},
        extraction_modes={41: "full", 42: "core_subset"},
        shadow_versions=[42],
        shadow_recorder=shadow_recorder,
        shadow_sample_rate=shadow_sample_rate,
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )


def test_v4_shadow_chain_runs_queued_analysis_without_touching_archive():
    def analyzer(client, prompt, original, record_meta=None):
        return _valuable_core_subset() if prompt == "shadow prompt" else _valuable()

    shadow_recorder = FakeShadowRecorder()
    repository = FakeArchiveRepository()
    ports = _ports_with_shadow(analyzer, shadow_recorder)
    ports._archive_repository = repository

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, analyzed)

    assert analyzed.accepted
    # 主链仍是 v41 直出，归档内容不受影响。
    assert analyzed.payload.archive.APPENDIX["__PROMPT_VERSION__"] == 41
    extraction = analyzed.payload.archive.EVENT_EXTRACTION
    assert [entity.id for entity in extraction.entities] == ["ENT1", "ENT2"]
    # 影子链路执行了 v42 子集分析并落盘对比记录。
    assert len(shadow_recorder.records) == 1
    record = shadow_recorder.records[0]
    assert record["primary_prompt_version"] == 41
    assert record["shadow_prompt_version"] == 42
    assert record["total_score"] == 6.5
    shadow_extraction = record["analysis"]["EVENT_EXTRACTION"]
    assert shadow_extraction["schema_version"] == "event-extraction/1.0"
    assert [entity["id"] for entity in shadow_extraction["entities"]] == ["ENT1", "ENT2"]
    assert record["extraction_quality"] is not None
    assert ports.shadow_statistics == {"recorded": 1, "failed": 0}


def test_different_prompt_shadow_prefers_primary_client_for_clean_comparison():
    manager = RotatingClientManager(["fake-v4", "fake-v4"])
    recorder = FakeShadowRecorder()
    ports = _ports_with_shadow(
        lambda client, prompt, original, record_meta=None: (
            _valuable_core_subset() if prompt == "shadow prompt" else _valuable()),
        recorder,
        client_manager=manager,
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, result)

    assert result.accepted
    assert manager.requests[1].get("target_client_name") == "client-fake-v4"
    assert recorder.records[0]["ai_model"] == "fake-v4"


def test_same_model_shadow_discards_result_if_client_or_model_drifts():
    manager = RotatingClientManager(["fake-v4", "glm-shadow"])
    recorder = FakeShadowRecorder()
    ports = _ports_with_shadow(
        lambda client, prompt, original, record_meta=None: (
            _valuable_core_subset() if prompt == "shadow prompt" else _valuable()),
        recorder,
        client_manager=manager,
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, result)

    assert result.accepted
    assert not recorder.records
    assert ports.shadow_statistics == {"recorded": 0, "failed": 1}


def test_v4_shadow_failure_does_not_affect_primary_chain():
    def analyzer(client, prompt, original, record_meta=None):
        if prompt == "shadow prompt":
            raise RuntimeError("shadow ai unavailable")
        return _valuable()

    shadow_recorder = FakeShadowRecorder()
    ports = _ports_with_shadow(analyzer, shadow_recorder)

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, analyzed)

    assert analyzed.accepted
    assert analyzed.payload.archive.APPENDIX["__PROMPT_VERSION__"] == 41
    assert not shadow_recorder.records
    assert ports.shadow_statistics == {"recorded": 0, "failed": 1}


def test_v4_shadow_sample_rate_zero_skips_shadow_chain():
    calls = []

    def analyzer(client, prompt, original, record_meta=None):
        calls.append(prompt)
        return _valuable_core_subset() if prompt == "shadow prompt" else _valuable()

    shadow_recorder = FakeShadowRecorder()
    ports = _ports_with_shadow(analyzer, shadow_recorder, shadow_sample_rate=0.0)

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    # 采样率为 0：影子链路整体不执行，只跑主链一次分析。
    assert calls == ["full prompt"]
    assert not shadow_recorder.records
    assert ports.shadow_statistics == {"recorded": 0, "failed": 0}


def test_v4_shadow_sample_rate_partial_is_deterministic_per_experiment():
    def analyzer(client, prompt, original, record_meta=None):
        return _valuable_core_subset() if prompt == "shadow prompt" else _valuable()

    shadow_recorder = FakeShadowRecorder()
    ports = _ports_with_shadow(
        analyzer, shadow_recorder, shadow_sample_rate=0.85,
        client_manager=RotatingClientManager(["fake-v4", "fake-v4", "fake-v4"]))

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    assert analyzed.accepted
    assert "shadow_task" not in analyzed.metadata

    ports._shadow_sample_rate = 0.86
    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    assert analyzed.accepted
    _run_queued_shadow(ports, analyzed)
    assert len(shadow_recorder.records) == 1


def test_shadow_skips_persisted_primary_version_that_left_production_pool():
    calls = []

    def analyzer(client, prompt, original, record_meta=None):
        calls.append(prompt)
        return _valuable()

    recorder = FakeShadowRecorder()
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "production prompt"},
        extra_prompt_versions={40: "historical prompt", 42: "shadow prompt"},
        extraction_modes={40: "full", 41: "full", 42: "full"},
        shadow_versions=[42],
        shadow_recorder=recorder,
        shadow_sample_rate=1.0,
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )
    original = _original()
    original["APPENDIX"] = {"__PROMPT_VERSION__": 40}

    analyzed = ports.analyze(HubEvent("analysis.requested", original, "news"))

    assert analyzed.accepted
    assert analyzed.payload.archive.APPENDIX["__PROMPT_VERSION__"] == 40
    assert calls == ["historical prompt"]
    assert not recorder.records
    assert ports.shadow_statistics == {"recorded": 0, "failed": 0}


def test_v4_archive_appendix_carries_extraction_quality_stats():
    ports, _ = _ports_for_intake()
    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    quality = analyzed.payload.archive.APPENDIX["__EXTRACTION_QUALITY__"]
    assert quality["unregistered_role_count"] == 0
    assert quality["role_type_conflict_count"] == 0
    # _original 正文包含“袭击”，v41 样例 surface 逐字命中。
    assert quality["surface_grounding"]["predicate"] == {"total": 1, "hit": 1}


def test_v4_shadow_versions_must_be_configured():
    try:
        EventV4PipelinePorts(
            FakeRegistry(FakeContext()), FakeClientManager(),
            archive_repository=FakeArchiveRepository(),
            shadow_versions=[99],
            shadow_recorder=FakeShadowRecorder(),
            analyzer=lambda *_, **__: _valuable(),
            scorer_factory=lambda _: FakeScorer(),
            retry_wait=wait_none(),
        )
    except ValueError as exc:
        assert "99" in str(exc)
    else:
        raise AssertionError("unknown shadow version should be rejected")

# ---------------------------------------------------------------------------
# 情报年龄分流（max_live_age_hours）


def _ports_with_age_gate(hours):
    ports, context = _ports_for_intake()
    ports._max_live_age_hours = hours
    return ports, context


def test_intake_routes_stale_intelligence_to_replay_lane():
    ports, _ = _ports_with_age_gate(24)
    stale = _original()
    stale["pub_time"] = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()

    result = ports.accept(HubEvent("intake.received", stale, "news"))

    assert result.accepted
    assert result.metadata.get("lane") == "replay"


def test_intake_keeps_fresh_intelligence_on_live_lane():
    ports, _ = _ports_with_age_gate(24)
    fresh = _original()
    fresh["pub_time"] = datetime.now(timezone.utc).isoformat()

    result = ports.accept(HubEvent("intake.received", fresh, "news"))

    assert result.accepted
    assert "lane" not in result.metadata


def test_intake_age_gate_disabled_by_default():
    ports, _ = _ports_for_intake()  # max_live_age_hours 默认 0
    stale = _original()
    stale["pub_time"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()

    result = ports.accept(HubEvent("intake.received", stale, "news"))

    assert result.accepted
    assert "lane" not in result.metadata


def test_plugin_emits_analysis_with_lane_priority():
    from ServiceComponent.pipeline.plugin import EventPipelinePlugin
    from ServiceComponent.runtime import EventPriority

    class StubRuntime:
        def __init__(self):
            self.emitted = []

        def emit(self, event, priority=None):
            self.emitted.append((event, priority))

    runtime = StubRuntime()
    event = HubEvent("intake.accepted", {"x": 1}, "news", metadata={"lane": "replay"})
    EventPipelinePlugin._on_intake_accepted(event, runtime)
    assert runtime.emitted[0][1] == EventPriority.REPLAY

    runtime2 = StubRuntime()
    event2 = HubEvent("intake.accepted", {"x": 1}, "news")
    EventPipelinePlugin._on_intake_accepted(event2, runtime2)
    assert runtime2.emitted[0][1] == EventPriority.LIVE


def test_intake_rejects_beyond_analysis_age_hard_limit():
    ports, context = _ports_for_intake()
    ports._max_analysis_age_hours = 168  # 7 天
    ancient = _original()
    ancient["pub_time"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()

    result = ports.accept(HubEvent("intake.received", ancient, "news"))

    assert not result.accepted
    assert result.reason == "stale_content"
    # cache 留痕并标 X（去重 + 审计），不会进入分析
    assert context.mongo_db_cache.updated[-1] == (
        {"UUID": ancient["UUID"]}, {"APPENDIX.__ARCHIVED__": "X"})
    audit = context.mongo_db_cache.db["intelligence_intake_rejected"].docs
    assert audit and audit[0]["reason"].startswith("stale_content")


def test_intake_hard_limit_allows_recent_within_limit():
    ports, _ = _ports_for_intake()
    ports._max_analysis_age_hours = 168
    recent = _original()
    recent["pub_time"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()

    result = ports.accept(HubEvent("intake.received", recent, "news"))

    assert result.accepted


def test_v4_shadow_chain_pins_client_group_when_configured():
    def analyzer(client, prompt, original, record_meta=None):
        return _valuable_core_subset() if prompt == "shadow prompt" else _valuable()

    shadow_recorder = FakeShadowRecorder()
    client_manager = RotatingClientManager(["fake-v4", "glm-x"])
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), client_manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "full prompt"},
        extra_prompt_versions={42: "shadow prompt"},
        extraction_modes={41: "full", 42: "core_subset"},
        shadow_versions=[42],
        shadow_recorder=shadow_recorder,
        shadow_client_group="shadow-group",
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, analyzed)

    assert analyzed.accepted
    assert len(shadow_recorder.records) == 1
    # 两次 AI 调用：主链不带分组，影子定向 shadow-group
    assert len(client_manager.requests) == 2
    assert "target_group_id" not in client_manager.requests[0]
    assert client_manager.requests[1].get("target_group_id") == "shadow-group"


def _ports_same_version_shadow(shadow_recorder, client_manager, *, client_group=None):
    return EventV4PipelinePorts(
        FakeRegistry(FakeContext()), client_manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        extraction_modes={41: "full"},
        shadow_versions=[41],           # 与主链同版本
        shadow_recorder=shadow_recorder,
        shadow_client_group=client_group,
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )


def test_shadow_same_version_skipped_without_client_group():
    shadow_recorder = FakeShadowRecorder()
    ports = _ports_same_version_shadow(shadow_recorder, FakeClientManager())

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert analyzed.accepted
    assert not shadow_recorder.records  # 同版本且未定向分组 → 跳过


class RotatingClientManager(FakeClientManager):
    """按调用顺序返回不同模型的客户端。"""

    def __init__(self, models):
        super().__init__()
        self._models = list(models)
        self._index = 0

    def wait_for_available_client(self, user, **kwargs):
        self.requests.append(kwargs)
        model = self._models[min(self._index, len(self._models) - 1)]
        self._index += 1
        manager = self

        class _Client(FakeClient):
            name = f"client-{model}"

            def get_current_model(self):
                return model

        return _Client()


def test_shadow_same_version_runs_with_client_group_and_avoids_primary_client():
    shadow_recorder = FakeShadowRecorder()
    # 主链 fake-v4，影子轮换到 glm-x → 模型不同，影子正常执行
    client_manager = RotatingClientManager(["fake-v4", "glm-x"])
    ports = _ports_same_version_shadow(
        shadow_recorder, client_manager, client_group="other-group")

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, analyzed)

    assert analyzed.accepted
    assert len(shadow_recorder.records) == 1  # 定向分组时同版本也执行（同 prompt 不同模型）
    assert len(client_manager.requests) == 2
    # 影子调用：定向分组 + 避开主链客户端（保证不同模型）
    shadow_kwargs = client_manager.requests[1]
    assert shadow_kwargs.get("target_group_id") == "other-group"
    assert "client-fake-v4" in shadow_kwargs.get("avoid_client_names", set())
    assert shadow_recorder.records[0]["ai_model"] == "glm-x"


def test_shadow_aborts_without_burning_call_when_model_matches_primary():
    calls = []

    def analyzer(client, prompt, original, record_meta=None):
        calls.append(prompt)
        return _valuable()

    shadow_recorder = FakeShadowRecorder()
    # 所有候选模型都与主链相同 → 影子放弃，analyzer 一次都不应被调用
    client_manager = RotatingClientManager(["fake-v4", "fake-v4", "fake-v4", "fake-v4"])
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), client_manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        extraction_modes={41: "full"},
        shadow_versions=[41],
        shadow_recorder=shadow_recorder,
        shadow_client_group="same-group",
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    analyzed = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    _run_queued_shadow(ports, analyzed)

    assert analyzed.accepted          # 主链不受影响
    assert not shadow_recorder.records
    assert ports.shadow_statistics == {"recorded": 0, "failed": 1}
    assert calls == ["v41 prompt"]    # 只有主链那一次调用，影子零消耗


def test_v4_semantic_validation_failure_retries_same_client_first():
    """结构/语义校验失败：第 2 次尝试定向同一客户端（同模型纠错），而非避让乱跳。"""
    calls = []

    def analyzer(client, prompt, original, record_meta=None):
        calls.append(prompt)
        return {"TAXONOMY": "政治与安全"} if len(calls) == 1 else _valuable()

    client_manager = FakeClientManager()
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), client_manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert result.accepted
    assert len(calls) == 2
    assert len(client_manager.requests) == 2
    # 第 2 次尝试按名定向同一客户端
    assert client_manager.requests[1].get("target_client_name") == "fake-client"
    # 第 2 次的 prompt 携带修正反馈
    assert "修正要求" in calls[1]


def test_v4_analysis_stats_records_attempts_and_outcome(tmp_path):
    stats = AnalysisStatsRecorder(tmp_path / "stats.db")
    ports = EventV4PipelinePorts(
        FakeRegistry(FakeContext()), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=lambda *_, **__: _valuable(),
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
        analysis_stats=stats,
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))
    assert result.accepted

    groups = stats.aggregate_by_model(days=1)
    assert len(groups) == 1
    g = groups[0]
    assert g["ai_model"] == "fake-v4"
    assert g["success_rate"] == 1.0
    assert g["attempts"] == 1 and g["items"] == 1


def test_v4_sensitive_falls_back_to_low_sensitivity_client_once():
    """内容安全拒绝：先换 low_sensitivity 标签客户端再试一次，成功则正常归档。"""
    calls = []

    def analyzer(client, prompt, original, record_meta=None):
        calls.append(prompt)
        if len(calls) == 1:
            return {"error": "content blocked", "api_error_code": "CONTENT_SAFETY"}
        return _valuable()

    client_manager = FakeClientManager()
    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), client_manager,
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert result.accepted  # 兜底成功
    assert len(calls) == 2
    # 第 2 次尝试带 low_sensitivity 标签过滤，并避开被拒的客户端
    assert client_manager.requests[1].get("required_tags") == {"low_sensitivity"}
    assert "fake-client" in client_manager.requests[1].get("avoid_client_names", set())


def test_v4_sensitive_terminal_when_fallback_also_blocked():
    """兜底客户端也拒绝 → 维持敏感终态。"""
    def analyzer(client, prompt, original, record_meta=None):
        return {"error": "content blocked", "api_error_code": "CONTENT_SAFETY"}

    context = FakeContext()
    ports = EventV4PipelinePorts(
        FakeRegistry(context), FakeClientManager(),
        archive_repository=FakeArchiveRepository(),
        prompt_table={41: "v41 prompt"},
        analyzer=analyzer,
        scorer_factory=lambda _: FakeScorer(),
        retry_wait=wait_none(),
    )

    result = ports.analyze(HubEvent("analysis.requested", _original(), "news"))

    assert not result.accepted
    assert result.reason.startswith("analysis_failed:")
    assert context.mongo_db_cache.updated[-1][1]["APPENDIX.__ARCHIVED__"] == "S"
