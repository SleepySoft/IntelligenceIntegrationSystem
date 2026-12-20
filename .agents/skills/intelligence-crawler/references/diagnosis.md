# 抓取故障定位

## 先确认是哪条流程

IIS 的 TaskManager 按 collector.domain_task_dirs 启动任务。核对实际配置、disabled_tasks、任务的 module_init 和 start_task，以及日志中的启动时间。静态目录索引无法证明任务实际在跑。

- 导入 CommonIntelligenceCrawlFlow 的任务使用扁平配置和 CrawlPipeline。配置可由 ProjectCatalog 静态定位。运行时覆盖代理、组合缓存过滤、注入提交处理器。
- 导入 feeds_craw_flow 的旧任务使用 Workflow/RssFeedsBasedCrawlFlow.py，按 fetch_content → scrubbers → CollectedData 处理。检查返回对象的 errors。旧代码可能把 HTTP 403 等失败记为 Got empty content at fetch。
- 两条路径均经 Workflow/CommonFlowUtility.py 进入 Hub。采集领域由服务上下文指定。按已有采集记录的 UUID 检查接收和归档，URL 用于来源去重。

## 分阶段查证

|现象|优先检查|
|---|---|
|发现为零|核对入口响应、真实发布时间、条目类型、频道过滤和页面选择器。200 也可能是空列表或提示页。|
|发现很多但新增少|比较相同时段的 entry_rounds、crawl_status、crawl_log。分开看 ignored、skipped 和 failed，抽查 state_msg 与 HTTP 状态。should_crawl 可能阻止已成功或已跳过的旧链接重跑，不要先清空状态。|
|正文短或带省略号|同一 URL 对比初始响应、可见 DOM、执行动作后 DOM、markdown_content 和 Hub 的 content。剔除推荐区后再判断正文长度。检查短稿、长稿和正文后续段落，不能只看字数。|
|页面确认框变化|检查可见对话框的文本及范围、首访和同一浏览器上下文的后续访问。以正文选择器为成功条件。记录跳转耗时，别仅靠固定 sleep。|
|提取成功仍未入库|分别查提交结果 queued、rejected、error，区分重复、超龄、校验和传输问题。queued 只确认接收。模型丢弃、重试、归档是后续独立步骤。|

## 两个实测案例

**NHK** 的任务文件为 task_crawl_nhk_ic.py，配置在 crawler_config_nhk.py。旧按钮失效后，正文只剩约一百字，相关推荐使总长度看似正常。核对 e_fetcher_kwargs.post_extra_action。当前 Fetcher 在步骤含 success 或 fail 时使用 v2，否则保留旧执行器。跳转整数相对当前步骤；STOP_OK 仅用于成功分支，STOP_FAIL 仅用于失败分支。以必需的末尾 wait 配合 fail=STOP_FAIL，使 RequiredActionFailed 进入临时失败路径。已完成确认的页面应直接通过。新页面布局需重新观测，勿照抄选择器。

**El País** 的详情页返回 403。公开 RSS 允许使用 HTML 节选，首个 content 可能是图片说明。RSSExcerpt 复用本轮 feed 条目，不再下载详情页。输出标注 [RSS excerpt]，短于 200 字符的正文不提交。报告覆盖限制，不把节选算作全文恢复或广告削减。

## 清理效果

IIS 中按 Scrubber/source_cleaners/README.md 和 Test/test_source_cleaners.py 操作。历史回放使用 `python Scripts/review_source_cleaners.py --host www.bbc.co.uk --patterns 10`。线上实测使用 `python Scripts/source_cleaning_report.py --domain news --daily --days 7`。增加 --matched-only 可单看匹配来源。对齐相同时间窗和分母，删除字符比例不等于模型费用变化。审查被删片段前后边界；原文缺失时注明不能逐字复核。
