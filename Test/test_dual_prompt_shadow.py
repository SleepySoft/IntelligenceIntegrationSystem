"""Validate both configured Shadows through the real domain and pipeline routing."""

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from tenacity import wait_none

from IISConfig import load_iis_config
from IntelligenceDomains.registry import build_domain_registry
from IntelligenceDomains.news.schema import RATE_LEVELS
from ServiceComponent.DomainResources import DomainResourceRegistry
from ServiceComponent.adapters import EventV4PipelinePorts
from ServiceComponent.intelligence_contracts import APPENDIX_FIELD, APPENDIX_PROMPT_VERSION
from ServiceComponent.pipeline import ARCHIVE_REQUESTED
from ServiceComponent.runtime import HubEvent
from test_event_v4_pipeline_adapter import (
    FakeArchiveRepository,
    FakeClientManager,
    FakeContext,
    FakeShadowRecorder,
    _original,
    _run_queued_shadow,
    _valuable_core_subset,
)
from test_industry_domain import _valuable_result


ROOT = Path(__file__).resolve().parent.parent


def _make_registry(repository, *, historical_shadow=False):
    config = load_iis_config(ROOT / "_config" / "iis_example.yaml")
    domains = config.get("intelligence_hub.domains")
    contexts = {}
    for entry in domains["list"]:
        detail = DomainResourceRegistry._load_detail(entry, str(ROOT / "_config"))
        ctx = FakeContext()
        ctx.name = entry["name"]
        ctx.domain_factory = detail.get("factory", "news")
        ctx.subsystem_config = detail.get("subsystems", {})
        # 复原历史实验配置。仅在隔离测试中启用两组历史实验。
        if historical_shadow and entry["name"] in {"industry", "news"}:
            ctx.subsystem_config.pop("text_recovery", None)
            ctx.subsystem_config["shadow"]["enabled"] = True
            if entry["name"] == "news":
                ctx.subsystem_config["shadow"].pop("paired_daily_limit", None)
                ctx.subsystem_config["shadow"].update(
                    versions=[54], sample_rate=0.01, experiment_id="news-v48-v54-prompt-20261213")
            if entry["name"] == "industry":
                ctx.subsystem_config["shadow"].pop("paired_daily_limit", None)
                ctx.subsystem_config["shadow"].update(
                    versions=[2, 8], sample_rate=0.25, comparison_mode="replicate_and_compare",
                    experiment_id="industry-v2-v8-prompt-20261213")
        contexts[ctx.name] = ctx
    registry = build_domain_registry(
        contexts.values(),
        default_name=domains["default"],
        factory_kwargs={"archive_repository": repository},
    )
    return registry, contexts


def _example_for_bucket(experiment_id, name, sample_rate, *, selected):
    for n in range(1, 10000):
        value = str(UUID(int=n))
        key = sha256(f"{experiment_id}\0{name}\0{value}".encode()).hexdigest()
        if (int(key[:16], 16) / float(1 << 64) < sample_rate) == selected:
            return {**_original(), "UUID": value}
    raise AssertionError("No deterministic sample fixture")


@pytest.mark.parametrize(
    "name,primary,candidate,shadow_versions,mode,rate,experiment_id",
    [
        ("news", 48, 55, (55,), "same_model", 0.02, "news-v48-v55-r1-20261218"),
        ("news", 48, 54, (54,), "same_model", 0.01, "news-v48-v54-prompt-20261213"),
        ("industry", 2, 9, (9,), "same_model", 0.05, "industry-v2-v9-r1-20261217"),
        ("industry", 2, 8, (2, 8), "replicate_and_compare", 0.25,
         "industry-v2-v8-prompt-20261213"),
    ],
)
@pytest.mark.parametrize("scenario", ["selected", "not_selected", "shadow_failure"])
def test_dual_prompt_shadow_config_and_archive_isolation(
    name, primary, candidate, shadow_versions, mode, rate, experiment_id, scenario, tmp_path, monkeypatch,
):
    repository = FakeArchiveRepository()
    monkeypatch.setattr("ServiceComponent.shadow_budget.DATA_PATH", tmp_path)
    registry, contexts = _make_registry(repository, historical_shadow=candidate in (54, 8))
    shadow = registry.require(name).subsystems.shadow
    catalog = registry.require(name).prompt_catalog
    assert registry.require("finance").subsystems.shadow.enabled is False
    assert (shadow.enabled, shadow.versions, shadow.comparison_mode,
            shadow.sample_rate, shadow.experiment_id) == (
                True, shadow_versions, mode, rate, experiment_id)
    assert catalog.sampling_versions() == [primary]
    assert catalog.spec_for(candidate).shadow_only
    assert (catalog.protocol_for(primary) is catalog.protocol_for(candidate)) == (candidate != 55)

    original = _example_for_bucket(experiment_id, name, rate, selected=scenario != "not_selected")
    # If an old source/cache explicitly carries a Shadow assignment, the main
    # path must still use the actual production version.
    original[APPENDIX_FIELD] = {APPENDIX_PROMPT_VERSION: candidate}
    if name == "industry":
        original.update(title="测试公司宣布裁员", content="测试公司正式宣布将裁员500人。")
    calls = []

    def analyzer(client, prompt, data, record_meta):
        version = record_meta["prompt_version"]
        assert prompt.startswith(catalog.text_for(version))
        calls.append((version, client.name, data["UUID"], data["content"]))
        if version == candidate and scenario == "shadow_failure":
            return {"unexpected": True}
        if name == "industry":
            return _valuable_result()
        return {**_valuable_core_subset(), "RATE": {key: levels[0][0] for key, levels in RATE_LEVELS.items()}}

    recorder = FakeShadowRecorder()
    ports = EventV4PipelinePorts(
        SimpleNamespace(default_name="news", resolve=contexts.get),
        FakeClientManager(), domain_registry=registry,
        archive_repository=repository, shadow_recorder=recorder,
        analyzer=analyzer, retry_wait=wait_none(),
    )
    result = ports.analyze(HubEvent("analysis.requested", original, name))
    assert result.accepted
    assert len(calls) == 1 and calls[0][0] == primary
    archive = ports.archive(HubEvent(ARCHIVE_REQUESTED, result.payload, name))
    assert archive.accepted
    before = [row.model_dump(mode="json") for row in repository.archives]
    assert len(before) == 1
    assert archive.payload[APPENDIX_FIELD][APPENDIX_PROMPT_VERSION] == primary

    _run_queued_shadow(ports, result)

    if candidate in (55, 9):
        assert shadow.paired_daily_limit == (10 if candidate == 55 else 5)
        assert len(calls) == (1 if scenario == "not_selected" else 2)
    records = recorder.records
    expected = ([] if scenario == "not_selected" else
                [v for v in shadow_versions if v != candidate or scenario != "shadow_failure"])
    assert [r["shadow_prompt_version"] for r in records] == expected
    assert all(r["domain_name"] == name and r["primary_prompt_version"] == primary
               and r["experiment_id"] == experiment_id for r in records)
    assert all(call[1:] == calls[0][1:] for call in calls[1:])
    assert (candidate in [call[0] for call in calls]) == (scenario != "not_selected")
    assert ports.shadow_statistics == {
        "recorded": len(expected), "failed": int(scenario == "shadow_failure"),
    }
    assert [row.model_dump(mode="json") for row in repository.archives] == before
