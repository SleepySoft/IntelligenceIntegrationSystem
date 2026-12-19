import os.path
import atexit
import time
import uuid
import logging
import datetime
import threading
import traceback
from flask import Flask
from typing import Tuple
from pathlib import Path
from functools import partial

from AIClientCenter.web.dashboard import AIDashboardService
from GlobalConfig import *
from ServiceComponent.HubApplication import HubApplication
from ServiceComponent.adapters import (
    EventV4PipelinePorts, IISAsyncTranslationExtension,
    IISUnarchivedReplayExtension)
from ServiceComponent.runtime import ScheduledMaintenancePlugin, RuntimeControlState
from ServiceComponent.runtime.status import HubStatusLogGate, format_hub_status
from Tools.SystemMonitorService import MonitorAPI
from Tools.SystemdWatchdog import is_watchdog_enabled, notify_ready, notify_alive, notify_stopping
from IISConfig import IISConfig, load_iis_config
from WebI18n import install_web_i18n
from ServiceComponent.UserManager import UserManager
from ServiceComponent.RSSPublisher import RSSPublisher
from ServiceComponent.DomainResources import DomainResourceRegistry
from IntelligenceDomains import build_domain_registry
from ServiceComponent.manual_debug_analysis import ManualDebugAnalysisService
from ServiceComponent.analysis_failure_dump import AnalysisFailureRecorder
from ServiceComponent.analysis_shadow import ShadowAnalysisRecorder
from ServiceComponent.analysis_stats import AnalysisStatsRecorder
from ServiceComponent.intelligence_contracts import APPENDIX_TIME_ARCHIVED, appendix_path
from AIClientCenter.core.manager import AIClientManager
from AIClientCenter.core.state_logger import ClientStateSQLiteLogger
from AIClientCenter.core.observation import CallObservationSQLiteLogger
from MyPythonUtility.proc_utils import find_processes
from IntelligenceHubWebService import IntelligenceHubWebService, WebServiceAccessManager, exclude_raw_data
from PyLoggingBackend import setup_logging, backup_and_clean_previous_log_file, limit_logger_level, LoggerBackend
from Tools.PerformanceLogger import setup_performance_logging, PERF_LOGGER_NAME

wsgi_app = Flask(__name__)
# 生产部署应通过仅部署机可读的环境文件固定该值；否则每次重启都会让既有
# Flask 签名会话失效。保留随机回退，保证开发环境未配置时仍能安全启动，
# 但随机回退不适用于多 worker/多实例部署。
wsgi_app.secret_key = os.environ.get("IIS_SESSION_SECRET") or str(uuid.uuid4())
wsgi_app.permanent_session_lifetime = datetime.timedelta(days=7)
wsgi_app.config.update(
    SESSION_COOKIE_SECURE=(
        os.environ.get("IIS_SESSION_COOKIE_SECURE", "false").strip().lower()
        in {"1", "true", "yes", "on"}
    ),
    SESSION_COOKIE_HTTPONLY=True,  # 防止JavaScript访问（安全）
    SESSION_COOKIE_SAMESITE='Lax'  # 防止CSRF攻击
)


logger = logging.getLogger(__name__)

self_path = os.path.dirname(os.path.abspath(__file__))


def _source_revision() -> str:
    """读取源码 revision；部署包没有 .git 时允许显式环境变量覆盖。"""
    configured = str(os.environ.get("IIS_BUILD_REVISION") or "").strip()
    if configured:
        return configured
    try:
        git_dir = Path(self_path) / ".git"
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            return (git_dir / head[5:].strip()).read_text(encoding="utf-8").strip()
        return head
    except OSError:
        return "unknown"


def show_intelligence_hub_statistics_forever(
        hub: HubApplication, *, poll_interval: float = 2.0,
        unchanged_log_interval: float = 60.0):
    gate = HubStatusLogGate(unchanged_log_interval)
    while True:
        statistics = hub.statistics
        now = time.monotonic()
        if gate.should_log(statistics, now):
            logger.info(format_hub_status(statistics))
        time.sleep(poll_interval)


def build_ai_client_manager(config: IISConfig):
    from AIClientCenter import build_manager, load_config, validate_config

    ai_config_path = Path(resolve_ai_client_config_file())
    clients, group_limits = load_config(ai_config_path)
    errors, warnings = validate_config(clients, group_limits)
    for warning in warnings:
        logger.warning("AI Client 配置: %s", warning)
    if errors:
        raise ValueError("AI Client 配置无效: " + "; ".join(errors))

    sqlite_db_file = config.get('ai_client_center.sqlite_db_file', 'ai_client_state_log.db')
    heartbeat_interval_sec = config.get('ai_client_center.heartbeat_interval_sec', 30)
    heartbeat_grace_sec = config.get('ai_client_center.heartbeat_grace_sec', 120)

    state_logger = ClientStateSQLiteLogger(
        sqlite_db_path=os.path.join(DATA_PATH, sqlite_db_file),
        run_id=str(time.time()),
        heartbeat_interval_sec=heartbeat_interval_sec,
        heartbeat_grace_sec=heartbeat_grace_sec
    )
    state_logger.start()

    observation_config = config.get('ai_client_center.call_observation', {}) or {}
    call_observer = None
    if observation_config.get('enabled', True):
        try:
            observation_db_file = observation_config.get(
                'sqlite_db_file', 'ai_client_observations.db')
            retention_days = observation_config.get('retention_days', 90)
            call_observer = CallObservationSQLiteLogger(
                sqlite_db_path=os.path.join(DATA_PATH, observation_db_file),
                retention_days=retention_days,
            )
        except Exception:
            logger.exception("AI Client 调用观测初始化失败，主调用链继续运行。")

    client_manager = build_manager(
        clients,
        group_limits,
        state_logger=state_logger,
        call_observer=call_observer,
    )

    logger.info("AI clients count: %s.", len(clients))
    logger.info("AI group limit count: %s.", len(group_limits))

    # 控制面只持有重载器；配置加载失败时旧池不发生任何变化。
    from AIClientCenter.factory_engine import AIClientConfigReloader
    client_manager.config_reloader = AIClientConfigReloader(
        client_manager, ai_config_path, allow_empty=False)

    return client_manager


def start_intelligence_hub_service(config) -> Tuple[HubApplication, IntelligenceHubWebService, AIClientManager]:

    # ------------------------------- AI Service -------------------------------

    client_manager = build_ai_client_manager(config)
    client_manager.start_monitoring()

    # ------------------------------- Core: IHub -------------------------------

    ai_analysis_thread = config.get('intelligence_hub.ai_analysis_thread', 1)
    ai_client_wait_timeout = config.get('intelligence_hub.ai_client_wait_timeout_sec', 60)
    max_inflight = config.get('intelligence_hub.max_inflight', 2000)
    submission_ack_timeout = config.get('intelligence_hub.submission_ack_timeout_sec', 30)
    mongodb_host = config.get('mongodb.host', 'localhost')
    mongodb_port = config.get('mongodb.port', 27017)
    mongodb_user = config.get('mongodb.user', '')
    mongodb_pass = config.get('mongodb.password', '')

    # -------------------------------- Domains --------------------------------

    domain_resources = DomainResourceRegistry.build_from_config(
        config,
        mongodb_params={
            'host': mongodb_host,
            'port': mongodb_port,
            'username': mongodb_user,
            'password': mongodb_pass,
        },
        db_name='IntelligenceIntegrationSystem',
    )
    logger.info(f"Domains: default='{domain_resources.default_name}', "
                f"list={domain_resources.describe_domains()}")
    # 领域行为在启动期一次性注册；主流程只按 domain_name 查定义。
    domain_registry = build_domain_registry(
        domain_resources.enabled_domains(),
        default_name=domain_resources.default_name,
    )
    for domain_ctx in domain_resources.enabled_domains():
        domain_ctx.event_registry = domain_registry.require(
            domain_ctx.name).event_registry
    services = {"domain_registry": domain_registry}

    scheduling_capacity = client_manager.get_scheduling_capacity()
    if ai_analysis_thread > scheduling_capacity:
        logger.warning(
            "AI analysis worker count (%d) exceeds schedulable client capacity (%d). "
            "建议将 intelligence_hub.ai_analysis_thread 调整为不大于 %d，"
            "或增加启用的 AI 客户端/分组并发上限。",
            ai_analysis_thread,
            scheduling_capacity,
            scheduling_capacity,
        )

    # 可选能力在组合根创建并注入；HubApplication 不知道翻译、VectorDB、集合或索引线程。
    failure_dump_directory = config.get(
        'intelligence_hub.analysis_failure_dump.directory',
        os.path.join(DATA_PATH, 'analysis_failures'),
    )
    if not os.path.isabs(failure_dump_directory):
        failure_dump_directory = os.path.join(self_path, failure_dump_directory)
    failure_recorder = AnalysisFailureRecorder(
        failure_dump_directory,
        enabled=config.get('intelligence_hub.analysis_failure_dump.enabled', True),
        max_files=config.get('intelligence_hub.analysis_failure_dump.max_files', 500),
    )
    # 影子链路：由各领域独立配置。正式结果持久化后投递到独立 Shadow worker，
    # 评估资产写入 MongoDB analysis_shadow，不占用分析 worker、不进入正式下游。
    shadow_domains = {}
    for domain_name in domain_registry.names():
        definition = domain_registry.require(domain_name)
        settings = definition.subsystems.shadow
        versions = tuple(getattr(settings, "versions", ()) or ())
        enabled = bool(getattr(settings, "enabled", False))
        if enabled and versions:
            shadow_domains[domain_name] = list(versions)
    shadow_recorder = None
    if shadow_domains:
        shadow_collection = domain_resources.default().mongo_db_cache.db[
            "analysis_shadow"]
        shadow_recorder = ShadowAnalysisRecorder(
            shadow_collection,
            enabled=True,
        )
        services["shadow_recorder"] = shadow_recorder
        logger.info(
            'Mongo shadow analysis enabled by domain: %s', shadow_domains)
    # 运行控制开关：组合根创建唯一实例，分别注入 pipeline 与 Web 层。
    control_state = RuntimeControlState()
    pipeline_ports = EventV4PipelinePorts(
        domain_resources,
        client_manager,
        domain_registry=domain_registry,
        client_wait_timeout=ai_client_wait_timeout,
        analysis_worker_count=ai_analysis_thread,
        failure_recorder=failure_recorder,
        shadow_recorder=shadow_recorder,
        analysis_stats=AnalysisStatsRecorder(
            os.path.join(DATA_PATH, 'analysis_stats.db')),
        code_revision=_source_revision(),
        max_live_age_hours=float(config.get(
            'intelligence_hub.max_live_age_hours', 0) or 0),
        max_analysis_age_hours=float(config.get(
            'intelligence_hub.max_analysis_age_hours', 0) or 0),
        control_state=control_state,
    )
    extensions = []
    manual_debug_service = ManualDebugAnalysisService(
        pipeline_ports,
        domain_resources,
        max_results=config.get('intelligence_hub.manual_debug.max_results', 50),
        worker_count=config.get('intelligence_hub.manual_debug.worker_count', 1),
    )
    extensions.append(manual_debug_service)
    services["manual_debug_analysis"] = manual_debug_service
    # 重放扩展始终安装（重试到期轮询是恢复机制的一部分，不能随配置关掉）；
    # replay_unarchived 只控制启动时是否自动回放未处理记录，False 时可经
    # POST /api/control/replay_unarchived 手工触发。
    replay_extension = IISUnarchivedReplayExtension(
        domain_resources,
        auto_replay=config.get('intelligence_hub.replay_unarchived', True),
        replay_newest_first=config.get('intelligence_hub.replay_newest_first', True),
        max_analysis_age_hours=float(config.get(
            'intelligence_hub.max_analysis_age_hours', 0) or 0))
    extensions.append(replay_extension)
    services["unarchived_replay"] = replay_extension
    # 批量分析是独立子系统（optional_subsystems.batch_analysis）：服务实例在
    # HubApplication 构造前创建并注入扩展，Web 端点在 hub_service 就绪后挂载。
    batch_analysis_service = None
    try:
        from BatchAnalysis.iis_integration import create_service as create_batch_service
        batch_analysis_service = create_batch_service(
            config=config,
            domain_resources=domain_resources,
            outcome_port=pipeline_ports,
            data_path=DATA_PATH,
        )
        if batch_analysis_service is not None:
            extensions.append(batch_analysis_service)
            services["batch_analysis"] = batch_analysis_service
    except Exception:
        logger.exception("批量分析子系统创建失败，IIS 主服务继续运行。")
    translation_enabled = config.get('intelligence_hub.translation.enabled', True)
    translation_client_group = config.get(
        'intelligence_hub.translation.client_group', 'translate_small')
    translation_extension = None
    if translation_enabled:
        from ServiceComponent.AsyncTranslationPatch import AsyncTranslationPatch, needs_translation

        def create_translation_patch(shutdown_flag, on_patched):
            return AsyncTranslationPatch(
                mongo_db_archive=domain_resources.default().event_v4_intelligence_collection,
                query_engine=domain_resources.default().event_v4_query_engine,
                ai_client_manager=client_manager,
                shutdown_flag=shutdown_flag,
                on_patched=on_patched,
                translated_revision="tr_patch_20260311",
                translation_group_id=translation_client_group,
                backfill_enabled=True,
                backfill_scan_limit_per_round=200,
                backfill_interval_sec=600,
            )

        translation_extension = IISAsyncTranslationExtension(
            default_domain=domain_resources.default_name,
            translator_factory=create_translation_patch,
            needs_translation=needs_translation,
        )
        extensions.append(translation_extension)
        services["translation"] = translation_extension

    # ------------------------- 向量子系统（可拆卸装配） -------------------------
    # 组合根只调用装配函数：VectorDB 客户端、索引扩展、聚合/图谱延迟服务、
    # 集合创建与就绪重试均封装在 VectorIntelligence 包内。装配失败不影响主链路。
    vector_search = None
    vector_handles = None
    try:
        from VectorIntelligence.iis_integration import create_vector_intelligence
        vector_handles = create_vector_intelligence(
            config, domain_resources=domain_resources)
    except Exception:
        logger.exception("向量子系统装配失败，IIS 主服务继续运行（向量能力禁用）。")
    if vector_handles is not None:
        extensions.extend(vector_handles.plugins)
        services.update(vector_handles.services)
        vector_search = vector_handles.search

    # ------------------------- 实体别名子系统（可拆卸装配） -------------------------
    # 在 Hub worker 启动前创建同一服务实例。权威抽取保留原始实体名；
    # 查询层继续使用确定性别名展开，图等派生视图再做非破坏性解析。
    entity_alias_service = None
    try:
        from EntityAlias.iis_integration import create_entity_alias
        entity_alias_service = create_entity_alias(
            config,
            vector_client=vector_handles.vector_client if vector_handles else None,
        )
        if entity_alias_service is not None:
            for _ctx in domain_resources.enabled_domains():
                _ctx.event_v4_query_engine.alias_expander = entity_alias_service.expand_names
            services["entity_alias"] = entity_alias_service
            from EntityAlias.iis_integration import create_auto_enrichment_extension
            entity_alias_enrichment = create_auto_enrichment_extension(
                config, entity_alias_service,
                archive_collections=[
                    ctx.event_v4_intelligence_collection
                    for ctx in domain_resources.enabled_domains()
                    if ctx.event_v4_intelligence_collection is not None
                ])
            if entity_alias_enrichment is not None:
                extensions.append(entity_alias_enrichment)
                services["entity_alias_auto_enrichment"] = entity_alias_enrichment
    except Exception:
        logger.exception("实体别名模块装配失败，IIS 主服务继续运行。")

    # V2 事实服务由影子观察和正式解析共用；正式路由仍可一键退回 shadow。
    entity_alias_v2_service = None
    alias_management = entity_alias_service
    entity_registry = entity_alias_service
    try:
        from EntityAliasV2.iis_integration import (
            create_entity_alias_v2,
            create_entity_alias_v2_shadow,
            create_production_registry,
        )
        entity_alias_v2_service = create_entity_alias_v2(config)
        entity_alias_v2_shadow = create_entity_alias_v2_shadow(
            config,
            v1_service=entity_alias_service,
            archive_collections=[
                ctx.event_v4_intelligence_collection
                for ctx in domain_resources.enabled_domains()
                if ctx.event_v4_intelligence_collection is not None
            ],
            service=entity_alias_v2_service,
        )
        if entity_alias_v2_shadow is not None:
            extensions.append(entity_alias_v2_shadow.extension)
            services["entity_alias_v2_shadow"] = entity_alias_v2_shadow.extension
        if entity_alias_v2_service is not None:
            services["entity_alias_v2"] = entity_alias_v2_service
        entity_registry = create_production_registry(
            config, service=entity_alias_v2_service, legacy=entity_alias_service)
        if entity_registry.mode != "shadow" and entity_registry.v2 is not None:
            from EntityAliasV2.management import AliasManagement
            alias_management = AliasManagement(entity_registry)
            for _ctx in domain_resources.enabled_domains():
                _ctx.event_v4_query_engine.typed_alias_expander = alias_management.expand_for_field
    except Exception:
        logger.exception("EntityAliasV2 装配失败，正式解析退回 V1。")

    # ------------------------- 情报实体解析（非破坏性旁表） -------------------------
    entity_resolution_service = None
    try:
        from EntityResolution.iis_integration import create_entity_resolution
        entity_resolution_service = create_entity_resolution(
            domain_resources=domain_resources,
            entity_registry=entity_registry,
        )
        if entity_resolution_service is not None:
            services["entity_resolution"] = entity_resolution_service
    except Exception:
        logger.exception("EntityResolution 装配失败，实体图继续使用只读降级模式。")

    # 实体图文字快照：每日 dump 当前窗口完整图及相对上次状态的结构增量；
    # 只读 MongoDB、只写 _export/_data，不调用 AI，也不改实体解析结果。
    entity_graph_snapshot_dumper = None
    try:
        from SituationViews.snapshot import create_snapshot_dumper
        entity_graph_snapshot_dumper = create_snapshot_dumper(
            config=config,
            domain_resources=domain_resources,
            entity_resolution_service=entity_resolution_service,
            entity_alias_service=alias_management,
            export_root=EXPORT_PATH,
            data_root=DATA_PATH,
        )
        if entity_graph_snapshot_dumper is not None:
            services["entity_graph_snapshot"] = entity_graph_snapshot_dumper
    except Exception:
        logger.exception("实体图快照导出器初始化失败，IIS 主服务继续运行。")

    # 实体统计、导出和聚合触发均为外围维护能力，不参与主处理链。
    from ServiceComponent.IntelligenceEntityFrequencyEngine import EntityFrequencyEngine
    from MyPythonUtility.AdvancedScheduler import AdvancedScheduler

    entity_frequency_engine = EntityFrequencyEngine(
        db_path=os.path.join(DATA_PATH, "entity_frequency.db"),
        event_collection=domain_resources.default().event_v4_event_collection,
    )
    services["entity_frequency"] = entity_frequency_engine

    def export_weekly():
        now = datetime.datetime.now()
        year, week, _ = now.isocalendar()
        context = domain_resources.default()
        if context.event_v4_intelligence_storage:
            context.event_v4_intelligence_storage.export_by_week(
                year=year, week=week, directory=os.path.join(EXPORT_PATH, "mongo_db_archive"),
                time_field=appendix_path(APPENDIX_TIME_ARCHIVED), add_timestamp=True)
        if context.mongo_db_cache:
            context.mongo_db_cache.export_by_week(
                year=year, week=week, directory=os.path.join(EXPORT_PATH, "mongo_db_cache"),
                time_field="created_at", add_timestamp=True)

    def export_monthly():
        target = datetime.datetime.now().replace(day=1) - datetime.timedelta(days=1)
        context = domain_resources.default()
        if context.event_v4_intelligence_storage:
            context.event_v4_intelligence_storage.export_by_month(
                year=target.year, month=target.month, directory=os.path.join(EXPORT_PATH, "mongo_db_archive"),
                time_field=appendix_path(APPENDIX_TIME_ARCHIVED), add_timestamp=True)
        if context.mongo_db_cache:
            context.mongo_db_cache.export_by_month(
                year=target.year, month=target.month, directory=os.path.join(EXPORT_PATH, "mongo_db_cache"),
                time_field="created_at", add_timestamp=True)

    def run_aggregation():
        # 聚合调度逻辑（24h 窗口判定等）在向量子系统内部，此处仅转发。
        if vector_handles is not None:
            vector_handles.run_aggregation()

    def build_entity_frequency():
        end = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        for _ in entity_frequency_engine.build_cache_with_progress(end - datetime.timedelta(days=1), end):
            pass

    def dump_entity_graph_snapshot():
        if entity_graph_snapshot_dumper is not None:
            try:
                entity_graph_snapshot_dumper.dump()
            except Exception:
                logger.exception("实体图文字快照生成失败，不影响其他维护任务。")

    def bootstrap_maintenance():
        dump_entity_graph_snapshot()
        end = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        for _ in entity_frequency_engine.build_cache_with_progress(end - datetime.timedelta(days=30), end):
            pass

    def configure_maintenance(scheduler):
        scheduler.add_weekly_task(export_weekly, task_id="export_mongodb_weekly_task", day_of_week="sun", use_new_thread=True)
        scheduler.add_monthly_task(export_monthly, task_id="export_mongodb_monthly_task", day=1, use_new_thread=True)
        scheduler.add_hourly_task(run_aggregation, task_id="summary_aggregation_hourly", use_new_thread=True)
        scheduler.add_hourly_task(build_entity_frequency, task_id="entity_frequency_hourly", use_new_thread=True)
        if entity_graph_snapshot_dumper is not None:
            snapshot_settings = config.get(
                "intelligence_hub_web_service.situation_views.snapshot", {}) or {}
            scheduler.add_daily_task(
                dump_entity_graph_snapshot,
                task_id="entity_graph_snapshot_daily",
                hour=int(snapshot_settings.get("hour", 3)),
                use_new_thread=True,
            )
        # 对话记录按周归档：散文件保留 7 天，周日将超过保留期的记录 append 进其所在周的 zip。
        retention_days = config.get('intelligence_hub.conversation_retention_days', 7)

        def compact_conversations():
            from ServiceComponent.conversation_compaction import compact_conversation_records
            compact_conversation_records(
                os.path.join(self_path, 'conversation'), older_than_days=retention_days)

        scheduler.add_weekly_task(compact_conversations, task_id="compact_conversation_weekly",
                                  day_of_week="sun", use_new_thread=True)

    extensions.append(ScheduledMaintenancePlugin(
        lambda: AdvancedScheduler(logger=logging.getLogger("Scheduler")),
        configure_maintenance,
        bootstrap_maintenance,
    ))

    hub = HubApplication(
        domain_resources=domain_resources,
        ai_client_manager=client_manager,
        worker_count=ai_analysis_thread,
        pipeline_ports=pipeline_ports,
        extensions=extensions,
        vector_search=vector_search,
        services=services,
        max_inflight=max_inflight,
        submission_ack_timeout=submission_ack_timeout,
    )
    hub.startup()

    # ----------------------- Main Service and Access Control -----------------------

    rpc_api_tokens = config.get('intelligence_hub_web_service.rpc_api.tokens', [])
    collector_tokens = config.get('intelligence_hub_web_service.collector.tokens', [])

    rss_base_url = config.get('intelligence_hub_web_service.rss.host_prefix', 'http://127.0.0.1:5000')
    public_search_limits = config.get('intelligence_hub_web_service.public_search', None)
    post_settings = config.get('intelligence_hub_web_service.posts', None)

    access_manager = WebServiceAccessManager(
        rpc_api_tokens=rpc_api_tokens,
        collector_tokens=collector_tokens,
        user_manager=UserManager(DEFAULT_USER_DB_PATH),
        deny_on_empty_config=True)

    hub_service = IntelligenceHubWebService(
        intelligence_hub = hub,
        access_manager=access_manager,
        rss_publisher=RSSPublisher(rss_base_url),
        public_search_limits=public_search_limits,
        post_settings=post_settings,
        domain_resources=domain_resources,
        control_state=control_state,
    )

    hub_service.register_routers(wsgi_app)

    # 任务效果看板是可复用的独立 Blueprint：这里只注入 IIS 的数据库路径和认证。
    # 初始化/查询失败不得影响核心服务启动。
    try:
        from AnalysisObservability.web import create_blueprint as create_analysis_observability
        observation_config = config.get('ai_client_center.call_observation', {}) or {}
        observation_db_file = observation_config.get(
            'sqlite_db_file', 'ai_client_observations.db')
        wsgi_app.register_blueprint(
            create_analysis_observability(
                analysis_db_path=os.path.join(DATA_PATH, 'analysis_stats.db'),
                call_db_path=os.path.join(DATA_PATH, observation_db_file),
                wrapper=hub_service.access_manager.login_required,
            ),
            url_prefix='/analysis-observability',
        )
    except Exception:
        logger.exception("AI 分析效果看板挂载失败，IIS 主服务继续运行。")

    # 批量分析子系统 Web 端点（服务已在扩展装配期创建）。
    if batch_analysis_service is not None:
        try:
            from BatchAnalysis.iis_integration import mount_web as mount_batch_web
            mount_batch_web(
                wsgi_app, batch_analysis_service,
                wrapper=hub_service.access_manager.login_required)
        except Exception:
            logger.exception("批量分析子系统 Web 挂载失败，IIS 主服务继续运行。")

    # 向量子系统的 /vector/ Blueprint（页面与 API）。仅当向量子系统装配成功时挂载；
    # 挂载同时把向量搜索的单一实现注入 Core Web 委托点，旧搜索入口行为不变。
    if vector_handles is not None:
        try:
            from VectorIntelligence.iis_integration import mount_to_iis as mount_vector_intelligence
            mount_vector_intelligence(
                wsgi_app,
                config=config,
                hub=hub,
                hub_service=hub_service,
                wrapper=hub_service.access_manager.login_required,
                doc_cleaner=exclude_raw_data,
                handles=vector_handles,
            )
        except Exception:
            logger.exception("向量子系统 Web 挂载失败，IIS 主服务继续运行。")

    # 实体别名 Web API 复用已注入分析主链的同一服务实例。
    if alias_management is not None:
        try:
            from EntityAlias.iis_integration import mount_to_iis as mount_entity_alias
            mount_entity_alias(
                wsgi_app,
                config=config,
                wrapper=hub_service.access_manager.login_required,
                vector_client=vector_handles.vector_client if vector_handles else None,
                service=alias_management,
            )
        except Exception:
            logger.exception("EntityAlias Web 挂载失败，IIS 主服务继续运行。")

    intelligence_views_settings = config.get(
        "intelligence_hub_web_service.intelligence_views", {}) or {}
    situation_scope = (
        intelligence_views_settings.get("situation")
        if isinstance(intelligence_views_settings, dict) else None
    )
    views_public_access = (
        bool(intelligence_views_settings.get("public_access", True))
        if isinstance(intelligence_views_settings, dict) else True
    )

    # 态势视图是只读的可拆卸 Web 扩展：展示范围由组合根注入，不接受页面 URL 改写。
    # 模块内部会隔离地名解析或路由初始化失败，避免影响 IIS 主服务启动。
    try:
        from SituationViews.iis_integration import mount_to_iis as mount_situation_views
        mount_situation_views(
            wsgi_app,
            config=config,
            domain_resources=domain_resources,
            wrapper=hub_service.access_manager.login_required,
            data_path=DATA_PATH,
            dashboard=situation_scope,
            public_scoped=views_public_access,
            entity_resolution_service=entity_resolution_service,
            entity_alias_service=alias_management,
        )
    except Exception:
        logger.exception("态势视图模块加载失败，IIS 主服务继续运行。")

    # 情报三视图是纯展示编排层：仅组合列表和 SituationViews 子页面，
    # 不访问 Hub 领域对象或数据库，初始化失败不影响任何既有页面。
    try:
        from IntelligenceViews.iis_integration import mount_to_iis as mount_intelligence_views
        mount_intelligence_views(
            wsgi_app,
            config=config,
            domain_resources=domain_resources,
            wrapper=hub_service.access_manager.login_required,
        )
    except Exception:
        logger.exception("情报三视图集成页加载失败，IIS 主服务继续运行。")

    # --------------------------------- End of Init ---------------------------------

    return hub, hub_service, client_manager


# ----------------------------------------------------------------------------------------------------------------------


# ------------------------------------- Path --------------------------------------

def build_dirs():
    # TODO: All not-project files will be put in this path. It's good for docker deployment.
    Path(LOG_PATH).mkdir(parents=True, exist_ok=True)
    Path(DATA_PATH).mkdir(parents=True, exist_ok=True)
    Path(CONFIG_PATH).mkdir(parents=True, exist_ok=True)
    Path(EXPORT_PATH).mkdir(parents=True, exist_ok=True)
    Path(PRODUCTS_PATH).mkdir(parents=True, exist_ok=True)


# -------------------------------------- Log --------------------------------------

IIS_LOG_FILE = os.path.join(LOG_PATH, 'iis.log')
HISTORY_LOG_FOLDER = os.path.join(LOG_PATH, 'history_log')


def config_log():
    backup_and_clean_previous_log_file(IIS_LOG_FILE, HISTORY_LOG_FOLDER)

    setup_logging(IIS_LOG_FILE)
    setup_performance_logging(os.path.join(LOG_PATH, 'perf.log'))

    # Disable 3-party library's log
    limit_logger_level("core")
    limit_logger_level("base")
    limit_logger_level("asyncio")
    limit_logger_level("pymongo")
    limit_logger_level("waitress")
    limit_logger_level("connectionpool")
    limit_logger_level("WaitressServer")
    limit_logger_level("proactor_events")

    limit_logger_level("urllib3")
    limit_logger_level("urllib3.connection")
    limit_logger_level("urllib3.connectionpool")
    limit_logger_level("urllib3.poolmanager")
    limit_logger_level("urllib3.response")
    limit_logger_level("urllib3.util.retry")

    # My modules
    limit_logger_level("Tools.RequestTracer")
    limit_logger_level("Tools.DateTimeUtility")
    limit_logger_level("PyLoggingBackend.LoggerBackend")
    limit_logger_level("AIClientCenter.services.token_rotator")


def run():
    build_dirs()
    config_log()

    # --------------------------------- Config --------------------------------

    config_file, fallback_file = resolve_iis_config_files()
    path_report = runtime_path_report()
    logger.info(
        "Runtime paths: source=%s, root=%s (%s)",
        path_report['source_root'], path_report['runtime_root']['path'],
        path_report['runtime_root']['selected_by'])
    for name, selected in path_report['configs'].items():
        logger.info(
            "Selected %s config: %s (by %s)",
            name, selected['path'], selected['selected_by'])
    config = load_iis_config(config_file, fallback_file=fallback_file)

    logger.info('Apply config: ')
    logger.info(config.dump_text())

    # 必须先于各业务 Blueprint/路由装配。翻译扩展只处理界面文案，不接触情报内容。
    install_web_i18n(
        wsgi_app, config.get("intelligence_hub_web_service.i18n", {}))

    # -------------------------------- Service ---------------------------------

    ihub, ihub_service, client_manager = start_intelligence_hub_service(config)

    log_backend = LoggerBackend(monitoring_file_path=IIS_LOG_FILE, cache_limit_count=100000,
                                link_file_roots={
                                    'conversation': os.path.abspath('conversation')
                                },
                                project_root=PRJ_PATH,
                                with_logger_manager=True)
    log_backend.register_router(app=wsgi_app, wrapper=ihub_service.access_manager.login_required)

    # 此面板挂在登录保护下；启用手动调用页以便验证指定 API/Harness Client。
    client_manager_backend = AIDashboardService(
        client_manager,
        enable_manual_calls=True,
        config_reloader=getattr(client_manager, 'config_reloader', None),
    )
    client_manager_backend.mount_to_app(
        app=wsgi_app,
        wrapper=ihub_service.access_manager.login_required,
        url_prefix='/monitor/ai-client-dashboard')

    # IIS 主配置编辑器只依赖配置 schema，不接触 MongoDB 或业务运行时。独立模式可在
    # 主服务无法启动（例如首次配置有误）时使用；嵌入模式复用后台登录保护。
    try:
        from IISConfiguration import IISConfigurationService, IISConfigurationWeb
        IISConfigurationWeb(
            IISConfigurationService(config_file, fallback_path=fallback_file),
            setup_ai_url='/monitor/ai-client-dashboard/config/',
        ).mount_to_app(
            wsgi_app,
            wrapper=ihub_service.access_manager.login_required,
            url_prefix='/admin/config',
        )
    except Exception:
        logger.exception("IIS 配置页面挂载失败，主服务继续运行。")

    # Monitor in the same process and the same service
    def _resolve_thread_name(tid: int):
        """将原生线程 ID 解析为 Python 线程名（仅对本进程有效）。"""
        for t in threading.enumerate():
            if t.ident == tid:
                return t.name
        return None

    monitor_update_interval = config.get('monitor.update_interval_sec', 5.0)
    monitor_thread_interval = config.get('monitor.thread_stats_interval_sec', 10.0)
    monitor_api = MonitorAPI(
        app=wsgi_app,
        wrapper=ihub_service.access_manager.login_required,
        prefix='/monitor',
        thread_name_resolver=_resolve_thread_name,
        update_interval_sec=monitor_update_interval,
        thread_stats_interval_sec=monitor_thread_interval,
    )
    self_pid = os.getpid()
    logger.info(f'Service PID: {self_pid}')
    monitor_api.monitor.add_process(self_pid)
    # 伴随进程（爬虫、向量库）可能单独调试或由独立 systemd 单元管理，启动顺序与
    # pid 都会变化；用周期重扫替代一次性注册。失效 pid 由 SystemMonitor 自行摘除
    # （NoSuchProcess 时 remove_process），这里只负责“加新”。
    companion_scripts = ('CrawlerServiceEngine.py', 'VectorDBBService.py')

    def refresh_companion_processes():
        for script_name in companion_scripts:
            try:
                for pid in find_processes(script_name):
                    if pid != self_pid and pid not in monitor_api.monitor.monitored_pids:
                        monitor_api.monitor.add_process(pid)
                        logger.info(f'Monitoring companion process: {script_name} (pid={pid})')
            except Exception:
                logger.warning(f'伴随进程监控扫描失败: {script_name}', exc_info=True)

    def _companion_monitor_worker():
        while True:
            refresh_companion_processes()
            time.sleep(60)

    refresh_companion_processes()
    threading.Thread(
        name='CompanionProcessMonitor', target=_companion_monitor_worker, daemon=True).start()
    monitor_api.start()
    ihub_service.set_monitor_api(monitor_api)

    # --------------------------- systemd watchdog ---------------------------
    watchdog_enabled = config.get('intelligence_hub.systemd_watchdog.enabled', True)
    watchdog_interval = config.get('intelligence_hub.systemd_watchdog.interval_sec', 10)
    watchdog_stop_event = None

    def _watchdog_worker():
        """后台线程：定时向 systemd 发送 WATCHDOG=1。"""
        if not is_watchdog_enabled():
            logger.info("systemd watchdog not enabled (NOTIFY_SOCKET/WATCHDOG_USEC not set). Skipping.")
            return

        notify_ready()
        logger.info(f"systemd watchdog started, interval={watchdog_interval}s")
        while not watchdog_stop_event.is_set():
            notify_alive()
            watchdog_stop_event.wait(watchdog_interval)
        notify_stopping()

    if watchdog_enabled:
        watchdog_stop_event = threading.Event()
        threading.Thread(name='SystemdWatchdog', target=_watchdog_worker, daemon=True).start()
    else:
        logger.info("systemd watchdog is disabled by config.")

    # ------------------------------------------------------------------------

    threading.Thread(name='ShowStatistics', target=partial(show_intelligence_hub_statistics_forever, ihub)).start()

try:
    run()
except Exception as e:
    print(str(e))
    print(traceback.format_exc())
else:
    # run() 完成的是应用装配；Launcher 的监控循环才负责维持主进程。
    # 不能在这里立即发送 STOPPING=1，否则 systemd 会在服务刚启动后进入停止状态。
    # atexit 只在 Python 正常退出时触发；systemd 强制终止时无需由应用重复通知。
    atexit.register(notify_stopping)
