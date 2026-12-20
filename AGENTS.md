# IntelligenceIntegrationSystem — Agent Guide

> 本文档供 AI 编码助手阅读。如果你第一次接触本项目，请先阅读本文件、`README.md` 和 `doc/event_v4_integration_handoff.md`。

---

## 1. 项目概述

**IntelligenceIntegrationSystem（IIS）** 是一个开源情报（OSINT）整合系统，核心流程为：

```
抓取新闻/情报 → 提交到情报中心 → AI 分析/评分/清洗 → 归档 → 发布/查询
```

系统从全球主流媒体抓取公开新闻（RSS 或列表页），通过 AI（LLM）进行结构化分析、评分、去重，最终将高价值情报归档到数据库，并通过 Web 提供检索、聚合、态势推演等功能。

当前生产主链为 **Event V4**。不兼容、不双读 V1/V2 数据；历史实现统一位于 `recycled/legacy_intelligence/`。

---

## 2. 技术栈

| 层级 | 技术 |
|------|------|
| 语言 | Python 3.11+ |
| Web 框架 | Flask（主服务）、FastAPI（部分子服务） |
| WSGI 服务器 | Waitress（Windows 默认）、Gunicorn（Linux 可选）、Flask dev server |
| 数据库 | MongoDB（文档存储）、SQLite（用户认证、AI 客户端状态日志） |
| 向量数据库 | ChromaDB + `sentence-transformers`（默认模型 `BAAI/bge-m3`） |
| 爬虫 | Playwright、requests、beautifulsoup4、crawl4ai、feedparser |
| AI 客户端 | OpenAI 兼容 API、SiliconFlow、Zhipu、Google Gemini、Ollama 等 |
| 数据校验 | Pydantic v2 |
| 任务调度 | APScheduler + 自定义 `AdvancedScheduler` |
| 前端 | 服务端渲染 Jinja2 模板 + 少量原生 JS/CSS（无前后端分离） |
| GUI（工具类） | PyQt5 |

---

## 3. 目录结构与模块划分

### 3.1 根目录核心文件

| 文件 | 职责 |
|------|------|
| `GlobalConfig.py` | 全局路径、代理、超时、默认端口等常量 |
| `IISConfig.py` | IIS YAML 配置 schema、默认值、校验和运行时投影 |
| `IntelligenceHub.py` | 兼容入口，只导出 `HubApplication` 与情报数据模型；不构造基础设施。 |
| `IntelligenceHubStartup.py` | **组合根**。读取配置、初始化 MongoDB/AIClientManager，并按配置安装流程端口、恢复、翻译、向量、维护、聚合和图谱扩展。 |
| `IntelligenceHubLauncher.py` | **WSGI 启动器**。自动选择 Waitress/Gunicorn/Flask dev server，带健康检查与自动重启 |
| `CrawlerServiceEngine.py` | **爬虫服务入口**。插件化任务管理、文件系统监控、热重载、爬虫治理后台 |
| `prompts_event_v4.py` | 新闻 Event V4 Prompt 的兼容导入壳；正式实现位于 `IntelligenceDomains/news/prompt.py` |

### 3.2 主要子目录

- **`AIClientCenter/`** — AI 客户端管理中心
  - 支持多厂商、多账号、Token 轮询、余额监控、故障切换
  - 关键类：`AIClientManager`, `BaseAIClient`, `StandardOpenAIClient`, `OuterTokenRotatingOpenAIClient`
  - 另支持基于本机命令行 Agent 的客户端（`harness/cli.py`：`CodexCLIClient` / `KimiCLIClient`），分 stateless（模拟单次调用）与 session（沿上下文续接、利用缓存省 Token）两种模式，调研见 `AIClientCenter/doc/AgentCLIResearch.md`
  - 配置工厂引擎位于 `AIClientCenter/factory_engine.py`：标准 Client 使用 YAML 工厂配置，内置短名称直接调用 `providers/`（及 harness）中的 `create_*_preset()` 预置；`providers/` 因而同时包含底层适配器与配置预置。自定义工厂可通过 `module:callable`、相对于 YAML 的 `./file.py:callable` 或宿主显式注册扩展，无需修改引擎。独立入口使用 `AIClientCenter/config/config.yaml`，IIS 使用 `_config/ai_clients.yaml`

- **`CrawlTasks/`** — 具体抓取任务模块
  - 每个文件对应一个媒体源的抓取逻辑（如 `task_crawl_bbc.py`, `task_crawl_nhk_ic.py`）
  - 由 `CrawlerServiceEngine.py` 动态加载，支持热重载

- **`IntelligenceCrawler/`** — 爬虫框架与治理
  - `CrawlerPlayground.py`：可视化“所见即所得”生成爬虫配置
  - `CrawlerCodeGenerator.py` / `CrawlerCodePrototype.py`：代码生成
  - `CrawlerGovernanceBackend.py` / `CrawlerGovernanceCore.py`：爬虫治理与调度
  - `CrawlPipeline.py` / `Discoverer.py` / `Extractor.py` / `Fetcher.py`：流水线组件
  - `skill/SKILL.md`：新增/修改媒体爬虫配置的项目级 Skill；包含配置契约、RSS/列表页/自定义过滤示例及离线验证脚本
  - 框架使用、正文截断排查、Action 调试和组件开发参阅 `.agents/skills/intelligence-crawler/SKILL.md`，包含离线示例和限量试跑工具。 该副本随主仓库提交，更新时从子模块 `IntelligenceCrawler/skills/intelligence-crawler/` 同步。

- **`ServiceComponent/`** — 业务组件层
  - `prompt_protocols.py`：Prompt 协议族机制（协议 = 前处理/后处理/校验链，目录 = 版本注册与抽样声明）
  - `IntelligenceHubDefines_v4.py`：V4 采集输入和 AI 分析结果模型
  - `event_v4_archive.py`：`ArchivedDataV4`、APPENDIX 构造与归档投影
  - `IntelligenceAnalyzerProxy.py`：AI 分析代理，调用 LLM 并解析结果
  - `EventV4QueryEngine.py` / `IntelligenceStatisticsEngine.py`：MongoDB 查询与统计
  - `IntelligenceVectorDBEngine.py` / `IntelligenceAggregationEngine.py` / `DynamicGraphEngine.py` / `adapters/iis_vector.py`：**兼容壳**，实现已迁至 `VectorIntelligence/`，仅 re-export
  - `text_language.py`：语言判定启发式（`needs_translation`，翻译/向量等扩展共享）
  - `IntelligenceScoringEngine.py`：评分引擎
  - `UserManager.py`：用户认证管理（SQLite）
  - `PostManager.py` / `RSSPublisher.py`：文章发布与 RSS 生成

- **`BatchAnalysis/`** — 批量分析子系统（可整体禁用）
  - `service.py`：把 R 状态未超龄积压提交 Provider Batch API（凌晨空闲、半价），完成后同协议链校验并经 `prepare_analysis_outcome` 公共后段回注归档；与实时主链共享 prompt 目录/消息构造/校验/归档后段，Batch 只换 AI 调用通道
  - `config.py`：`optional_subsystems.batch_analysis` 配置读取（enabled/model/lookback_days/max_items/poll_interval_sec）
  - `web.py`：`/api/control/batch_analysis` 端点；`iis_integration.py`：两阶段装配（HubApplication 前创建服务注入扩展，hub_service 后挂 Web）
  - job/item 状态持久化 `_data/analysis_batch.db`，重启续轮询、回注幂等；启用需 `ai_clients.yaml` 有 MiMo key

- **`VectorIntelligence/`** — 向量情报子系统（低耦合，可整体禁用）
  - `extension.py`：向量索引 Hub 扩展（订阅 `archive.completed` / `extension.translation.completed`，自有队列与后台线程，翻译等待基于 `text_language.needs_translation` 自判）
  - `vector_engine.py` / `aggregation.py` / `graph.py`：向量检索、情报聚合、动态图谱引擎
  - `search.py`：向量搜索业务（召回→Mongo 回填→`vector_score`→分页）；经 `IntelligenceHubWebService.set_vector_search_handler` 注入 Core，旧 `/intelligences/query?search_mode=vector_*` 入口委托同一实现
  - `web.py`：`/vector/` Blueprint（`/vector/search`、`/vector/clusters`、`/vector/graph` 及 `/vector/api/*`），模板/静态资源在包内
  - `iis_integration.py`：唯一装配入口（`create_vector_intelligence` + `mount_to_iis`），由组合根在 try/except 内调用
  - `config.py`：集合名/chunk 参数单一事实源与 `intelligence_hub.vectordb` 配置读取
  - 详细设计与迁移计划见 `doc/vector_intelligence_subsystem_refactor.md` 与 `doc/20261015_vector_subsystem_coupling_audit_and_plan.md`

- **`WebI18n/`** — Web 界面国际化基础设施（不处理情报内容翻译）
  - `extension.py`：安装 Flask-Babel，按 `?lang` → session → `Accept-Language` → 默认值选择语言，并注入模板上下文和 `Content-Language`
  - `translations/<catalog>/LC_MESSAGES/messages.po`：翻译文本的可审阅事实源；当前中文目录为 `zh_Hans`，英文使用 msgid 回退
  - 同目录的 `messages.mo`：运行时使用的编译产物，必须与 `.po` 一起提交；不得手工编辑
  - 对外语言使用 BCP 47（如 `zh-CN`、`pt-BR`），gettext 目录名通过 `web.i18n.supported_locales` 显式映射（如 `zh-CN: zh_Hans`），不得自行用连字符/下划线猜测
  - `static/js/iis_i18n.js`：浏览器端 `IIS_I18N.t()`；动态文案由 Jinja `tojson` 从同一 gettext catalog 注入，不维护第二套 JS 翻译文件
  - `templates/_article_i18n.html`：文章卡片、详情弹窗等跨页面共用词条；使用这些共享渲染器的页面必须加载该片段和 `iis_i18n.js`
  - 完整边界、进度和操作命令见 `doc/20261025_web_interface_i18n_design.md`

- **`EntityAlias/`** — 实体别名子系统（标准名 ⇄ 别名映射，相对独立，可作独立项目）
  - `service.py`：解析（精确→模糊/部分→可选向量）、批量接口、CRUD、查询时别名展开（`expand_names`）
  - `store.py`：JSONL 文本存储（事实源，git 管理，按类型分文件、按标准名排序、原子重写）
  - `index.py` / `normalize.py`：内存精确索引与归一化；`vector.py`：可选最近名向量召回（IIS 集成时复用 VectorDB 独立集合 `entity_alias_names`，模块不 import VectorDB）
  - `model.py`：实体 = 主标准名+`localized`（lang→该语言标准名）+别名（带 `lang`/`role`: abbr/full/former）+ `native_lang` + `type`（person/organization/country/location/animal/commodity/other/uncertain）+ `status`（unverified/verified）+ `description` + `refs`（外部标识，如 wikidata QID）；`resolve` 支持 `lang=<代码>|native` 返回对应语言标准名
  - `wikidata.py`：在线建议源（本地未命中时查 Wikidata；描述性 UA、0.5s 节流、429 退避、SQLite 缓存 7 天、代理可配）；`register_from_wikidata` 预填多语言数据补录回本地
  - `index.py`：精确索引 + bigram 倒排预过滤（≥2 万名字自动启用）；容量实测与拐点见 README
  - `web.py`：`/entity-alias/` Blueprint（resolve/lookup/entities CRUD API）；登录用户通过 `/entity-alias/manage` 独立管理全局 `ent2_*`（兼容 `ent_*`）、固定别名和主标准名，标准名切换保留旧名称；该页不管理 `ctx_*` 或 EntityRef 解析，删除也不级联清理解析引用
  - 设计/容量/改进文档：`doc/20261016_entity_alias_subsystem.md`
  - `data/`：git 管理的别名数据（JSONL）；`skill/SKILL.md`：AI 调用方指南
  - 查询时展开：挂载后组合根把 `expand_names` 注入各领域 `EventV4QueryEngine.alias_expander`，实体过滤（PEOPLE/LOCATION/ORGANIZATION）自动展开为全别名 `$in` 查询
  - 历史补录：`Scripts/entity_alias_backfill.py scan` 产出未注册实体工作清单 → AI 填写 `action` → `register` 执行

- **`EntityAliasV2/`** — SQLite 类型化事实库。正式模式下由 `management.py` 联通实体图、别名管理与按类型查询。`window.py` 在同一领域窗口中复用首轮证据，二次推断不持久化。
  - 定期复核高频节点按 `EntityAliasV2/README.md` 操作，使用 `Scripts/entity_graph_alias_review.py` 和 `Scripts/apply_reviewed_aliases.py`。临时称呼仅通过 EntityResolution 绑定已复核的具体引用，保留已有人工决定。

- **`EntityResolution/`** — 与具体情报绑定的实体指称解析（非破坏性旁表）
  - `EntityRef = domain_name + intelligence_uuid + local_entity_id`，以 Event V4 的 `ENT*` 为稳定锚点；不改写权威 `EVENT_EXTRACTION`
  - `service.py`：把单条或多条情报实体引用批量指定到全局 `ent2_*`（兼容 `ent_*`） 或语境 `ctx_*`，支持改派、清除、审计和撤销
  - `store.py`：MongoDB 分开保存全局解析、语境实体、语境解析和审计，避免泛称污染全局固定别名
  - `iis_integration.py`：按情报域装配并注入态势实体图；模块失败时 IIS 主服务和只读图继续运行
  - `Scripts/rebuild_entity_reference_index.py`：从权威归档重建带 `local_entity_id` 的事件索引，默认 dry-run，`--apply` 写入
  - 实体图中未解析 ref 按“名称 + 类型 + 国家”临时连接（不持久化）；人工指定的 `ent2_*`/`ent_*`/`ctx_*` 优先，可把同名误合并 ref 拆到不同标准实体
  - 登录用户用 radio 选择目标录入全局 `ent2_*`（兼容 `ent_*`） 或语境 `ctx_*` 表；登记和消歧是独立、可连续执行的动作，登记不接收情报 UUID，消歧可多选具体情报引用并指向刚登记或已有的目标
  - 设计与实施说明：`doc/20261021_entity_identity_resolution_and_wiki_design.md`、`doc/20261021_entity_resolution_implementation_plan.md`

- **`VectorDB/`** — 向量数据库服务
  - `VectorDBBService.py`：独立 Flask 服务，提供向量存储、检索、聚类 API
  - `VectorStorageEngine.py`：底层存储引擎（基于 ChromaDB）
  - `ClusterAnalysisPipeline.py` / `aggregation/`：聚类分析与离线/在线聚合

- **`Scraper/`** — 抓取抽象层
  - `ScraperBase.py`, `RequestsScraper.py`, `PlaywrightRawScraper.py`, `PlaywrightRenderedScraper.py`, `Crawl4AI.py`

- **`Tools/`** — 通用工具
  - `MongoDBAccess.py`：MongoDB 封装（带导出功能）
  - `DateTimeUtility.py`, `CommonPost.py`, `RSSFetcher.py`, `CyberSecurity.py` 等

- **`MyPythonUtility/`** — 可复用基础设施
  - `AdvancedScheduler.py`, `ArbitraryRPC.py`, `DictTools.py`, `FileSqliteHyridDB.py`, `ObserverNotifier.py`, `ChatLLM.py`, `WsReverseRPC.py` 等

- **`PyLoggingBackend/`** — 自定义日志后端
  - 支持日志文件监控、Web 查看器、历史归档、TLS 线程隔离日志

- **`Workflow/`** — 抓取流程编排
  - `CommonFlowUtility.py`：通用提交流程（提交到 `/collect`）
  - `RssFeedsBasedCrawlFlow.py`：基于 RSS 的简易抓取流程
  - `IntelligenceCrawlFlow.py`：适配 IIS 的抓取流程

- **`OperationsDashboard/`** — Linux tmux 运维仪表盘（独立组件）
  - `dashboard.py`：读取极简 YAML，递归创建窗口与面板，并保存/恢复实际 tmux 布局
  - `dashboard.yaml`：默认窗口配置；部署差异可写入 `_config/dashboard.yaml`
  - `panels/`：每项显示内容均为独立前台脚本，包括总览、服务日志和系统监控
  - `README.md`：布局语法、快捷键、扩展面板与开机启动说明
  - 外部稳定入口为 `Scripts/iis_dashboard.sh`，供 systemd 和桌面启动项使用

- **`deploy/`** — Linux 单命令部署工程（与业务代码隔离）
  - `iisctl` / `iis_deploy.py`：统一部署控制入口；当前 M0 提供零第三方依赖的只读 `doctor`
  - `dependency_profiles.yaml`：声明 `core`/`crawler`/`vector`/`gui`/`dev`/`full` 的组合、服务与浏览器能力；具体 pip 包仍位于 `deploy/requirements/*.txt`
  - 部署测试严格分为 `deploy/tests/web/`、`bootstrap/`、`installer/`；网页只验证配置/临时管理员秘密等产物，bootstrap 只准备 Python，installer 只消费预制输入
  - `AUDIT_AND_ROADMAP.md`：落地阻塞项、部署身份模式、阶段计划和逐阶段验收标准
  - 首版目标为 Ubuntu 22.04/24.04、Debian 12 x86_64 的 `core` profile；VectorDB 后置

- **`Test/`** — 演示/测试脚本
  - 以 `Test` 开头，但多为手动运行的演示代码，非自动化单元测试

- **`Scripts/`** — 运维脚本
  - `UserManagerConsole.py`：用户增删改查
  - `rebuild_vector_index.py`：重建向量索引
  - `MongoDBShiftDatetime.py`, `mongodb_exporter.py`：数据迁移/导出

### 3.3 数据/配置目录（程序与数据分离）

| 目录 | 用途 |
|------|------|
| `_config/` | 用户手动编辑的独立配置：`iis.yaml`、`ai_clients.yaml`、`collector.json` 等 |
| `_data/` | 程序运行时数据（向量库、SQLite、爬虫治理记录）**需重点备份** |
| `_export/` | 程序导出的数据（JSON、MongoDB 导出） |
| `_log/` | 日志文件及历史归档 |
| `_products/` | 产物目录（预留） |

运行目录默认仍位于源码项目根。生产部署可设置 `IIS_RUNTIME_ROOT`，统一把上述六个下划线
目录定位到该根下；`IIS_CONFIG_DIR`、`IIS_DATA_DIR` 等单目录变量优先级更高。
`PRJ_PATH`/`SOURCE_PATH` 始终表示源码根，不得改成运行目录。用 `deploy/iisctl paths` 查看
最终路径、选择来源和实际使用的 IIS/AI Client/Collector 配置文件。

---

## 4. 构建与运行

### 4.1 环境准备

1. 安装 Python 3.11+
2. 安装并启动 MongoDB（默认 `localhost:27017`）
3. 下载向量模型 `BAAI/bge-m3`（供 VectorDB 使用）
4. 克隆仓库并拉取子模块：
   ```bash
   git submodule update --init --recursive
   ```

### 4.2 安装依赖

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r AIClientCenter/requirements.txt
pip install -r MyPythonUtility/requirements.txt
pip install -r IntelligenceCrawler/requirements.txt
pip install -r PyLoggingBackend/requirements.txt

# 安装 Playwright 浏览器
playwright install chromium
```

若依赖冲突，可尝试：
```bash
pip install -r requirements_freeze.txt
```

### 4.3 配置

1. **主配置**：复制 `_config/iis_example.yaml` → `_config/iis.yaml`
   - 只填写部署差异；默认值、严格 schema 校验和组件运行时投影位于 `IISConfig.py`
   - 主配置使用简短分区：`server`、`database`、`hub`、`access`、`features`、可选 `web`
   - 公开搜索限制位于 `web.public_search`；未登录用户仅允许按内容主时间搜索
2. **AI 服务配置**：复制 `_config/ai_clients_example.yaml` → `_config/ai_clients.yaml`
   - 每项公共字段为 `factory`、`name`、`group`、`enable`（默认 `true`，设为 `false` 可保留但禁用条目），其余参数直接传入工厂；组并发统一配置在顶层 `group_limits`。本机 harness 可使用 `AIClientCenter/config/config.yaml` 独立验证。
3. **用户数据库**：手工运行时可用 `python Scripts/UserManagerConsole.py` 创建管理员；部署
   配置页会生成临时 `0600` password-file，由无人值守 installer 创建初始管理员并成功后删除

### 4.4 启动服务

完整功能需要启动 **3 个进程**（可分布在不同机器）：

**A. 核心 Web 服务**
```bash
python IntelligenceHubLauncher.py
```
- 默认监听 `0.0.0.0:5000`
- 公开页面：`http://localhost:5000/`
- 后台登录：`http://localhost:5000/login`

**B. 爬虫服务**
```bash
python CrawlerServiceEngine.py
```
- 自动加载 `CrawlTasks/` 目录下的抓取模块
- 内置爬虫治理 HTTP 后台（默认端口 `18000`，含日志查看器）

**C. 向量数据库服务（可选）**
```bash
python VectorDB/VectorDBBService.py \
  --db-path ./_data/VectorDB \
  --model /path/to/bge-m3 \
  --agg-store-dir ./_data/Aggressive
```
- 默认监听 `127.0.0.1:8001`
- 提供语义搜索、相似推荐、情报聚类能力

---

## 5. 代码风格与开发约定

### 5.1 语言与注释
- 代码中注释以 **中文** 为主，部分关键模块（如 `IntelligenceHubDefines_v4.py`）使用英文 docstring
- 日志输出以中文为主，便于运维阅读
- 类名/函数名使用英文，遵循 PEP 8

### 5.2 数据模型
- 所有子系统使用 `ServiceComponent.IntelligenceHubDefines_v4`、`event_v4_archive` 与 `event_engine.extraction`；不得复制事件字段或 Registry 规则
- 跨组件共享的 schema 版本、状态码、集合后缀、内容时间来源和 UUIDv5 命名空间统一定义在 `ServiceComponent.intelligence_contracts`；不得在业务模块重复声明
- `CollectedData`：独立于分析版本的采集端原始数据契约
- 情报域路由的外部字段统一为 `domain`，服务内部统一为 `domain_name`；默认领域由
  `hub.domains.default` 指定。新数据不得写 `subsystem`，该名称只允许出现在旧请求、旧配置、
  历史 APPENDIX/SQLite 列和兼容导入边界。领域资源集中在 `_config/domains/<name>/`，由
  `DomainResourceRegistry` 在启动时注册。
- `informant`（通常为来源 URL）是来源去重键，不能为空；`UUID` 仅是内部主键，非法或缺失时在 intake 分配一次 `uuid4` 并写入 cache，不得根据 URL 派生 UUID
- `AnalysisResultV4`：V2 顶层分析字段加 `EVENT_EXTRACTION`；以 `TAXONOMY == "NonIntelligence"` 区分低价值结果
- `EVENT_EXTRACTION` 的存储契约始终是完整的 `event-extraction/1.0`；当前新闻正式 Prompt v55 面向 LLM 使用核心子集、RATE 等级词和结构化低价值原因。服务端通过 `event_engine.extraction.complete_core_extraction` 补齐完整契约，并按 `IntelligenceHubDefines_v4.RATE_LEVELS` 映射分数；历史演进见 `doc/20261013_event_v4_extraction_subset_design.md`
- `ArchivedDataV4`：分析结果加 `UUID`、`INFORMANT`、事件派生速查字段和 `APPENDIX`；`EVENT_EXTRACTION` 内嵌且是权威事件数据
- Mongo `_id` 不是业务字段，读取后必须清除；`UUID` 始终表示文章 ID
- `RAW_DATA`、评分、主时间、归档时间、翻译修订等系统元数据均位于 `APPENDIX`，键名只允许在 `intelligence_contracts.py` 定义；基本查询和前端输出默认移除 `APPENDIX`
- 派生事件索引直接保存实体/地域名称快照，不使用实体 UUID；事件索引失败不得阻塞文章归档
- **不要**在业务代码中随意构造裸字典，应通过 `check_sanitize_dict()` 校验

### 5.3 并发模型
- `HubRuntime` 使用事件队列和 worker：`intake.received → analysis.requested → archive.completed`。
  运行时不解析 payload；各子系统可使用各自的数据结构。
- AI worker 数由配置 `intelligence_hub.ai_analysis_thread` 控制，建议 ≤ AI 客户端数量。
- 入口在返回 `queued` 前等待 intake/archive 阶段确认；在途数量由
  `intelligence_hub.max_inflight` 限制，避免 AI 变慢时无限积压。
- 未归档 cache 恢复、翻译、向量索引、导出、实体频率、聚合、图谱均为独立插件；关闭或初始化失败不能阻塞主链路。
- 情报年龄分流：`intelligence_hub.max_live_age_hours`（默认 0=不启用）设置后，intake 按 pub_time/collect_time 计算情报年龄，超龄记录的分析事件进 REPLAY 低优先级车道而非 LIVE 主队列，防止冷启动/久停后旧情报堵主链。
- 情报年龄硬上限：`intelligence_hub.max_analysis_age_hours`（默认 0=不启用）设置后，超旧情报直接不分析——intake 拒绝（cache 标 X 留痕 + 审计，采集端记 SKIPPED），回放/重试时批量标 X 跳过。三层语义：新鲜→LIVE 主队列 / 超龄→REPLAY 慢车道 / 超旧→弃用。
- 恢复插件始终安装（重试到期轮询依赖它）；`intelligence_hub.replay_unarchived` 只控制启动时是否自动回放未处理记录——设为 `false` 即手工模式，经 `POST /api/control/replay_unarchived`（或控制面板按钮）按需回放；`POST /api/control/discard_pending` 支持 `scope: pending|retry|all` 批量弃用未完成/重试中记录。
- cache 的处理终态协议仍使用 `APPENDIX.__ARCHIVED__`；该字段属于运行状态，不是 V1/V2 归档 DTO，恢复器不得另造判定字段。
- `/collect` 应答契约：`resp` ∈ `queued`（已接收）/ `rejected`（明确拒绝，必带 `reason`，如 `collected_data_duplicated`、`validation_error:*`、`invalid_token`，重试无意义）/ `error`（可重试的传输或内部错误）；采集端经 `Workflow.CollectorSubmission.normalize_collect_response` 解析，拒绝记 SKIPPED、错误缓存重试。
- intake 拒绝（校验失败、重复）会写入 `{集合前缀}intake_rejected` 审计集合（uuid/informant/source/title/reason/rejected_at），不进 cache 队列，仅用于离线审计；写入失败不影响 intake。
- 影子分析链路（保守灰度）按领域配置：在 `_config/domains/<name>.json` 的 `subsystems.shadow` 声明 `enabled`、`versions`、`sample_rate`、`comparison_mode` 和可选 `client_group`。版本号只在该领域 Prompt Catalog 内解释；没有配置的领域不执行 shadow。主链成功后对同一输入执行影子版本，失败绝不影响主链。`same_model` 用同一客户端比较不同 prompt，且其 Shadow 版本不得与 `sampling=True` 的正式版本池重叠；`different_model` 可用同一 prompt 对比不同模型。抽样判定对整次事件只做一次，保证多版本配对完整。
- 影子结果作为领域化评估资产统一写入 MongoDB `analysis_shadow` 集合，以 `domain_name + source_uuid` 查询并建立索引，不进入正式归档、事件索引或向量库。有影子数据的情报在详情页显示「影子对比」入口；默认领域页面为 `/shadow/compare/<uuid>`，其他领域为 `/<domain>/shadow/compare/<uuid>`，按单变量规则配对并展示 RATE、事件结构和抽取质量差异。CLI 为 `Scripts/compare_shadow_records.py`。归档 APPENDIX 的 `__EXTRACTION_QUALITY__` 仅供聚合参考，不参与归档判定。

### 5.4 错误与重试
- AI 分析使用 `tenacity` 进行指数退避重试（最多 3 次）
- 错误统一分类法（`ServiceComponent/analysis_errors.py`）：network / rate_limit / provider_fatal（4xx 非安全）/ content_safety / json_syntax / schema_shape（结构校验）/ semantic_rule（Registry 语义规则）；每类有差异化路由（`RETRY_POLICY`）：结构/语义错误**同客户端带反馈纠错一次**（按名定向），网络/限流换客户端，内容安全直接终态
- HTTP 400（敏感词/参数错误）视为**不可重试**，标记为 `ARCHIVED_FLAG_SENSITIVE`——但会**先换一次带 `low_sensitivity` 标签的客户端兜底一次**（`_config/ai_clients.yaml` 条目可配 `tags: [low_sensitivity]`），兜底也拒绝才终态；`strong` 等标签预留给能力分层
- 其他错误标记为 `ARCHIVED_FLAG_ERROR`
- **IIS 侧效果统计**（`ServiceComponent/analysis_stats.py`）：每次调用与每件终态持久化到 `_data/analysis_stats.db`（模型×prompt版本 的成功率/首过率/敏感率/错误分布/延迟），与 AIClientCenter 观测库分工（那边管客户端健康）；离线报告用 `Scripts/analysis_model_report.py`
- Client 标签通道：`ai_clients.yaml` 条目级 `tags` 列表 → 工厂引擎挂载到 `client.tags`；`AIClientManager.wait_for_available_client(required_tags=...)` 按标签过滤；校验失败的 ClientCenter 反馈已带 `error_class` 标签
- Prompt 前缀缓存、V48 生产消息布局、无损校验归一化、Client 能力分层和异步 Batch 的
  调查结论见 `doc/20261019_ai_analysis_cache_batch_client_strategy.md`；V48 已启用，文档中
  标为后续方向的能力不得视为现有运行能力。
- 新闻生产只抽样 v55，影子为 v48，v54 保留供手工对比。行业生产只抽样 v9，影子为 v2。历史灰度版本的构造器和完整静态文本已清理，
  `doc/prompt_versions/reports/` 仅保留历史灰度依据；不得把报告中版本视为可运行能力。
  缓存中残留的旧版本分配在恢复时会记录 warning、改派到相应领域的正式版本并写回，不阻塞主链。

### 5.5 插件/爬虫加载与开关
- `CrawlerServiceEngine.py` 的 `TaskManager` 在启动时扫描 `CrawlTasks/` 加载任务；watchdog 文件监控目前在代码中被注释，**新增/修改任务需重启服务生效**（重载管线 `submit_reload` 存在，恢复 observer 即可热重载）
- 任务级开关：`_config/collector.json` 的 `collector.disabled_tasks`（插件名列表，如 `task_crawl_investing`）在加载前拦截并停掉同名运行中任务，重启生效
- 采集领域归属由 `collector.domain_task_dirs` 的“领域名 → 任务目录”映射确定；单领域旧布局才
  回退 `collector.default_domain`。`TaskManager` 必须把该领域注入 `ServiceContext.domain_name`，
  Collector 的每个 `/collect` 载荷必须包含同值 `domain`，任务代码不得覆盖配置归属。
- 每个插件需暴露 `module_init(ctx)` 和 `start_task(stop_event)` 两个钩子
- `stop_event` 为 `threading.Event`，插件应在每次迭代中检查其状态以实现优雅退出
- **最高优先级配置契约**：同一份 `CRAWLER_CONFIG` 在 CrawlerPlayground、生成配置和 CrawlPipeline 中必须保持字段与运行语义一致；Playground 不可编辑的未知字段、嵌套扩展参数和 callable hook 必须无损透传。具体规则与回归测试要求见 `IntelligenceCrawler/AGENTS.md`。

### 5.6 日志
- 使用 `PyLoggingBackend` 统一日志管理
- 关键日志文件：
  - `_log/iis.log`：主服务日志
  - `_log/crawls.log`：爬虫服务日志
  - `_log/perf.log`（核心 Web / Hub）：结构化 JSON 性能日志
  - VectorDB 服务使用自包含的 `VectorDB/perf_logger.py`，默认写入 `logs/vector_perf.log`，可通过环境变量 `VECTOR_PERF_LOG` 覆盖；记录搜索/向量化耗时、内存、CPU、队列深度等
- 日志会自动轮转、归档到 `_log/history_log/`
- 可通过 `limit_logger_level()` 压制第三方库噪音

### 5.7 Web 界面国际化（新增或修改页面时必须遵守）

- 国际化范围只包括网站自身的导航、按钮、表头、帮助、空状态、错误提示、`title`、
  `aria-label`、日期和数字周边文案。`EVENT_TITLE`、`EVENT_BRIEF`、`EVENT_TEXT`、实体名、
  event surface、来源原文等情报内容必须原样展示，**绝对不能作为 gettext msgid**。
- Jinja 界面文本以英文 msgid 编写，例如 `{{ _('Refresh') }}`；中文翻译写入
  `WebI18n/translations/zh_Hans/LC_MESSAGES/messages.po`。缺少翻译时允许安全回退到英文
  msgid，不能因漏译导致页面 500。
- 页面根节点必须使用 `<html lang="{{ ui_locale|default('zh-CN') }}">`。UUID、URL、模型名、
  服务名、Prompt 版本、内部 ID、JSON 和代码块继续标记 `translate="no"` / `notranslate`。
- JavaScript 中不得新增面向用户的硬编码字符串。页面按作用域把 gettext 结果写入
  `window.IIS_I18N_MESSAGES`（必须使用 Jinja `tojson`），脚本通过 `IIS_I18N.t(key, params)`
  读取。`{message}`、`{count}` 等 placeholder 在 msgid、译文和调用处必须保持一致。
- 使用 `ArticleRenderer`、`ArticleDetailRenderer` 或 `ArticleModalManager` 的模板必须在这些
  脚本之前依次加载 `{% include '_article_i18n.html' %}` 和 `/static/js/iis_i18n.js`；不得在
  每个页面复制同一批卡片/弹窗词条。
- 可独立挂载的 Blueprint 应在注册模板路由前调用 `WebI18n.ensure_web_i18n(app)`。完整 IIS
  由 `IntelligenceHubStartup.py` 按配置安装；重复安装由扩展自行规避。子系统独立测试必须
  同样能渲染页面，不能隐式依赖组合根。
- 新页面或新控件提交前逐项检查：可见文案、动态错误/空状态、按钮 tooltip、ARIA、弹窗、
  iframe 标题、URL 状态和语言切换。URL 无需在每个链接强行复制 `lang`，同源页面以 session
  为可靠回退；若重建外层 URL，不得误删已有 `lang` 参数。
- 新增语言时，在 `_config/iis.yaml` 的 `web.i18n.supported_locales` 增加 BCP 47 → catalog
  映射，用 `pybabel init` 建目录并翻译；不得把代码改成中英二选一。
- 更新词条的标准流程：

  ```bash
  pybabel extract -F babel.cfg \
    -k _ -k gettext -k ngettext:1,2 -k lazy_gettext -k iis_msg:1 \
    -o /tmp/iis_messages.pot .
  pybabel update -i /tmp/iis_messages.pot \
    -d WebI18n/translations -l zh_Hans
  pybabel compile -d WebI18n/translations
  ```

  `.pot` 是临时文件不提交；提交 `.po` 和 `.mo`。提取配置只扫描 Web 路由与模板，避免业务
  代码中普通 `_` 变量被误识别。
- 每批页面迁移保持小提交，并至少验证中文、英文、`Content-Language`、HTML `lang`、JS 语法
  和独立 Blueprint 渲染。相关测试为 `Test/test_web_i18n.py`、
  `Test/test_web_translation_friendliness.py` 及该页面所属子系统测试。
- 当前已迁移公共视图壳、情报列表/卡片/分页、详情外壳/弹窗、聚合页，以及态势子系统的
  地域图、实体关系图和实体时间线；查询页、详情正文协议标签、Vector 页面及管理页仍需
  逐页面迁移。

---

## 6. 测试策略

- 项目依赖 `pytest` 和 `pytest-asyncio`，但 `Test/` 目录下目前以**手动演示脚本**为主
- 没有 CI/CD 流水线，也没有自动化测试套件
- 如果需要添加测试，建议：
  1. 在 `Test/` 目录下新增 `test_*.py` 文件
  2. 对 `ServiceComponent` 中的引擎类（如 `EventV4QueryEngine`, `IntelligenceScoringEngine`）编写单元测试
  3. 对 Pydantic 模型进行边界值测试

运行测试：
```bash
pytest Test/
```

---

## 7. 安全注意事项

1. **Token 鉴权**
   - `/collect`（采集提交）和 `/api`（RPC）分别使用独立 Token
   - Token 配置在 `_config/iis.yaml` 的 `access.collector_tokens`、`access.rpc_tokens` 中
   - 生产环境建议设置 `deny_on_empty_config: true`，禁止空配置时放行

2. **用户认证**
   - 后台页面使用 Flask Session；生产部署从私密环境变量 `IIS_SESSION_SECRET` 读取稳定签名
     密钥，持久会话 7 天。未配置时仅为开发兼容而随机生成，重启会使既有会话失效；公网
     HTTPS 部署设置 `IIS_SESSION_COOKIE_SECURE=true`
   - 密码使用 `bcrypt` 哈希存储在 `_config/Authentication.db`
   - 可通过 `Scripts/UserManagerConsole.py` 管理用户

3. **代理与网络**
   - `GlobalConfig.py` 中定义了 `DEFAULT_PROXY`（SOCKS5 `127.0.0.1:10808`）
   - 采集外网新闻通常需要代理/VPN，配置在独立的 `_config/collector.json`

4. **数据隔离**
   - 程序目录与数据目录分离（`_config/`、`_data/`、`_log/`、`_export/`）
   - 部署容器时只需挂载这些目录，无需映射整个项目根目录

---

## 8. 常见问题与排查

| 现象 | 排查方向 |
|------|----------|
| AI 分析线程一直等待客户端 | 检查 `_config/ai_clients.yaml` 是否配置正确；检查 AI 服务余额/网络 |
| VectorDB 无法初始化 | 确认 `VectorDBBService.py` 已启动；确认模型路径正确；查看 `_log/iis.log` |
| 向量搜索慢/超时/503 | 检查 VectorDB 的 `logs/vector_perf.log`（或 `VECTOR_PERF_LOG` 指定路径）中 `vectordb_async_search` 耗时；确认 `VECTOR_MAX_CONCURRENT_SEARCHES` 与 `VECTOR_JOB_MAX_WORKERS` 是否满足并发需求；查看 `/api/status/memory` 中 `jobs.search` 指标 |
| 爬虫不执行 | 检查 `CrawlerServiceEngine.py` 是否启动；检查 `CrawlTasks/` 目录下模块是否有语法错误 |
| 登录失败 | 确认已通过 `Scripts/UserManagerConsole.py` 创建用户；检查 `_config/Authentication.db` 是否存在 |
| 依赖安装失败 | 先升级 `pip`；若仍失败，尝试 `pip install -r requirements_freeze.txt` |

---

## 9. 关键外部依赖版本

以下版本在 `requirements.txt` 中明确指定，升级前请充分测试：

- `fastapi==0.115.12`
- `Flask==3.1.1`
- `Flask-Babel==4.0.0`
- `pymongo==4.13.0`
- `pydantic==2.11.5`
- `chromadb==1.2.1`
- `playwright==1.52.0`
- `crawl4ai==0.6.3`
- `faiss-cpu==1.11.0`
- `torch==2.9.0`（在 `requirements_freeze.txt` 中）

---

## 10. 文档索引

| 文档 | 内容 |
|------|------|
| `README.md` | 中文项目介绍、部署教程、已接入媒体列表 |
| `doc/event_v4_integration_handoff.md` | Event V4 架构、存储契约与切换状态 |
| `doc/hub_runtime_refactor.md` | 当前 HubRuntime、领域端口与外围扩展的边界、事件链和测试说明 |
| `doc/20260817_domain_ui_plugin_rendering.md` | 情报域 UI 区块、整页和独立页面扩展协议 |
| `doc/20261013_event_v4_extraction_subset_design.md` | Event V4 抽取 Schema 核心子集协议（v42）设计、依据与灰度路径 |
| `doc/20261017_role_topic_conflict_investigation.md` | 议题槽错位与角色名误用调查、topic 槽类型检测、prompt v45 与 news Registry 1.6 修复 |
| `doc/20261025_web_interface_i18n_design.md` | Web 界面国际化边界、locale 契约、实施进度与 catalog 维护流程 |
| `doc/prompt_versions/README.md` | 当前 v55 完整 Prompt、生成校验方式及历史灰度/对比报告索引 |
| `doc/subsystems_overview.md` | 各可选子系统的装配模式、耦合边界、配置键与挂载时序；含 SubSystem/ 收拢重构计划 |
| `doc/feed_20261017_survey.md` | 数据源普查：死源清单、新源列表页实测（Guardian/Euronews/Moscow Times/TOI/Africanews 等）与接入建议 |
| `AIClientCenter/README.md` | AI 客户端中心说明 |
| `IntelligenceCrawler/README.md` | 爬虫框架说明 |
| `VectorDB/README.md` | 向量数据库说明 |
| `PyLoggingBackend/README.md` | 日志后端说明 |
| `MyPythonUtility/README.md` | 通用工具库说明 |

---

> **最后更新**：由 AI 助手根据项目实际内容整理。若项目结构或配置方式发生变化，请同步更新本文件。
