# EntityAlias V2（事实库、影子观察与正式解析）

V2 是与现有 `EntityAlias/` 数据隔离的 SQLite 实现，不读取、迁移或修改 V1 JSONL。它可按
`shadow / prefer_v2 / v2_only` 三种模式接入 EntityResolution；推荐先用 `prefer_v2`，让 V2
处理满足安全策略的候选，其余回退 V1。

## 核心模型

- 实体拥有唯一稳定的 `canonical_type`。
- canonical、localized name 和 aliases 都属于同一实体，不各自保存类型。
- 加载/查询时派生 `(normalized_name, canonical_type) -> candidates[]` 类型化索引。
- 同一个名称可以属于不同类型的实体，也可以属于多个同类型实体。
- `EntityID` 才是身份键；类型化名称只是候选召回键。
- `mention_type` 是单次抽取值，先规范化为 `canonical_type` 再召回。
- V2 只做候选召回和保守精确解析；角色、谓词、正文等上下文判断仍属于
  `EntityResolution`。

## 为什么使用 SQLite

V2 不再以 git 可审阅的纯文本为目标。SQLite 提供事务、唯一约束、索引、外键和原子更新，
也允许后续扩展批量导入、审核状态、候选统计和全文/模糊检索，而不需要整文件重写。

只有显式启用的 shadow 才会创建数据库。独立调用方也可以直接选择路径：

```python
from EntityAliasV2 import EntityAliasV2Service, SQLiteAliasV2Store

store = SQLiteAliasV2Store("_data/entity_alias_v2.db")
service = EntityAliasV2Service(store)
```

## 保守解析状态

`service.resolve(name, mention_type=...)` 返回：

| status | 含义 |
|---|---|
| `resolved` | 唯一、已核实、可直接使用的同类型候选 |
| `ambiguous` | 缺少类型，或同名同类型存在多个候选 |
| `type_conflict` | 名称存在，但没有同类型候选 |
| `context_required` | 唯一别名绑定仍明确要求上下文判断 |
| `unverified` | 唯一候选未经核实 |
| `not_found` | 名称不存在 |
| `invalid_type` | 抽取类型无法规范化 |

除 `resolved` 外，服务均不会给出最终身份。`allow_unverified=True` 仅供显式实验使用。

## 存储结构

- `entities`：实体 ID、canonical type、状态与描述。
- `entity_names`：名称、语言、名称种类、角色和是否要求上下文。
- `entity_refs`：Wikidata 等外部 ID，并保证 `(namespace, value)` 全局唯一。
- `meta`：V2 schema 版本。

数据库约束只禁止同一实体内部的重复名称。跨实体重名是合法数据，查询结果自然成为候选集。

## 正式解析策略

事实层的 `verified/unverified` 与单次名称绑定是两个判断。生产适配器首轮接受：

- V2 原本已返回 `resolved` 的唯一直接名称；
- 唯一、类型匹配、带 Wikidata QID 的直接名称，即使实体仍是 `unverified`；
- 唯一、带 Wikidata QID、长度不少于 2 且请求携带 ISO 国家上下文的人物简称。

第二轮仅在同一次查询、同一领域内取首轮证据。简繁等价的直接名可以独立绑定。
带国家职务的人名需要对应候选已经出现在窗口中。缺国别的人物上下文别名还要求
候选有唯一国家证据，并满足名称长度和形态要求。类型冲突、候选不唯一、国别矛盾
时不追加绑定。人工指定优先，二次推断不会写回事实库或参与下一次推断。

配置示例：

```yaml
optional_subsystems:
  entity_alias_v2:
    mode: prefer_v2
    trust_wikidata: true
    contextual_person_aliases: true
    require_country_for_contextual_person: true
    min_contextual_name_length: 2
```

模式含义：

- `shadow`：V2 不进入正式解析；
- `prefer_v2`：V2 命中优先，未命中或弃权时回退 V1；
- `v2_only`：正式解析只使用 V2，适合完成观察后收口。

## 管理与复核

正式模式下，实体图的全局搜索、固定别名和管理页共用 V2。prefer_v2 保留 V1
旧 ID 的读写路径。查询展开只使用同类型无歧义的可信直接名称。编辑固定别名保留
未提升的上下文名称。单篇人工改派仍走 EntityResolution。

将完整实体图接口响应保存为 graph.json 后，可离线导出高频未解析节点及其关系。
先核对原文、类型和外部 ID。特定语境的名称只对具体引用改派，稳定名称可加入
`reviewed_names.json`。下列预演命令只使用内存副本。加 `--apply` 先备份再写入，
有同类型名称冲突则整批回滚。仅声明 `qid` 的记录在实体缺失时跳过。需要新建时显式增加 `canonical`，
使用本地 Wikidata 缓存核准的 `qid` 或独立的 `local_key`，二选一。没有 QID 时不要猜。
新增实体标记为 verified，已有实体保留核实状态。脚本可重复运行。

### Agent 定期复核

默认只看新闻实体图中至少涉及三篇文章、仍按名称展示的人物、组织、地缘实体和地点。
每轮先统计总量，量大时可加 `--limit 50` 优先处理最常见项。文件仅存本地。
在项目根目录使用 iis 环境执行以下命令。

```bash
work=$(mktemp -d)
curl -fsS http://127.0.0.1:5000/situation/api/scoped/entity-graph -o "$work/graph.json"
python Scripts/entity_graph_alias_review.py "$work/graph.json" --min-articles 3 > "$work/pending.jsonl"
wc -l "$work/pending.jsonl"
python Scripts/apply_reviewed_aliases.py _data/entity_alias_v2/entities.db
```

1. 检查图的时间范围、领域和截断标记。使用同窗口的 `SituationViewEngine.entity_graph_references`
   对照每条引用的文章、名称、类型、国家和相邻关系。已有人工决定优先。
2. 稳定身份按上面的事实库流程复核，确认预演清单无误后加 `--apply` 写入。
   同名、借代或只在特定事件中等价的名称不要登记为固定别名。
3. 具体引用先用 `EntityResolutionService.search_contextual` 查已有目标，必要时再
   `create_contextual`。按 `domain_name + intelligence_uuid + local_entity_id` 检查
   归档与现有分配，使用 `assign_many` 明确记录 actor 和 reason。保留 decision_id 以便
   `undo`。依据不足时保留原节点，避免只为清空清单而合并。
4. 重新请求图并复跑清单。分别记录实体库改动、引用数、未决数和服务健康。
   运行时审计、快照及数据库备份不入 Git，提交经过复核的名称及相关代码。

## IIS Shadow

`optional_subsystems.entity_alias_v2_shadow.enabled` 打开后，组合根安装归档观察扩展：

- V2 事实库：`_data/entity_alias_v2/entities.db`
- 影子观察与补录 ledger：`_data/entity_alias_v2/shadow.db`
- Wikidata 缓存：`_data/entity_alias_v2/wikidata_cache.sqlite`
- 内存队列：`EntityAliasV2ShadowEnrichment`

以上资源都不与 V1 共享。是否注入 EntityResolution 仅由 `entity_alias_v2.mode` 决定，shadow
开关本身不会改变正式结果。V2 不改写权威归档。Wikidata 唯一精确同名候选只会创建 `unverified` 实体；Wikidata aliases
默认标为 `context_required`。同一 QID 后续出现不同 canonical type 时记为 `type_conflict`，
不会修改已有实体类型或建立第二个实体。补录结果按名称和类型记入 ledger。失败冷却 1 天，未命中、歧义及类型冲突冷却 30 天，之后再次遇到才重查。

只读查看影子进度：

```bash
python Scripts/entity_alias_v2_shadow_report.py
```

运行测试：

```bash
pytest -q Test/test_entity_alias_v2.py Test/test_entity_alias_v2_production.py Test/test_entity_alias_v2_shadow.py
```
