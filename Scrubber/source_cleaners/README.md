# 按新闻源清理提交正文

旧 RSS 流程完成 HTML 转换后、通用 Pipeline 完成提取后，均经过
`CrawlContext.submit_collected_data`。这里按 flow_name 和 URL 的精确 hostname
选择插件。只修改发往 Hub 的副本。原始采集对象和失败重试缓存保留原文，Hub
收到和后续保存的是清理后的文本。Playground 预览仍展示提取阶段的输出。

## 如何分析一个新来源

以下命令只读本机 MongoDB 的采集缓存，默认取近七天的入库记录，可设置带时区的
`--since` 和 `--until`。仅查询 informant 和 content，按主机汇总。重复行按出现过的
文章数计数。仅在指定 `--patterns` 时打印样本行，输出可能包含文章内容。

```bash
python Scripts/review_source_cleaners.py --host www.bbc.co.uk --patterns 15
python Scripts/review_source_cleaners.py --tokens
```

1. 对照多篇原文检查重复内容所在位置。正文中间的组件需要明确结束边界，不能仅凭
   “推荐”“广告”等词截断后文。常见人名和反复引用的事实也会高频出现。
2. 在本目录增加与任务名相同的 Python 模块，提供无副作用的 `clean(text: str) -> str`。
   在 `__init__.py` 的 PLUGINS 中登记任务名和站点。不要动态加载外部输入指定的模块。
3. 为匹配、不匹配、尾部正文保留、重复执行增加测试。正文不足 80 字符、保留不足
   原长度的 1/7、长度未缩短、异常或返回类型错误时保留原文。日志只记来源和长度或失败类别。
4. 用相同时间窗回放比较。默认统计字符，`--tokens` 需要 tiktoken，首次使用可能下载
   编码表。cl100k_base 用于横向估算，不等同于模型账单。命中后查看爬虫日志中的
   `source_cleaner`。更改插件后需重启爬虫。

## 2026-12-19 首批规则与回放

时间窗为 UTC 2026-12-12 00:00 至 12-19 14:44，按 MongoDB ObjectId 筛选，
只比较正文。回放按主机推断任务名，生产还校验任务名。既有记录未经改写。
已清理过的入库记录再次回放时，结果仅代表还可清理的部分。

|来源|规则|命中 / 样本|正文估算 Token 减少|
|---|---|---:|---:|
|El País 与 Cinco Días|分享工具、署名卡和授权页脚、节选阅读链接|805 / 810|40.7%|
|NHK|带多条时间戳的篇末推荐列表|343 / 475|57.9%|
|ABC Australia|社交分享、Google 推广与 iView 横幅|470 / 492|21.7%|
|Al Jazeera|分享栏及首尾标记齐全的文中推荐|664 / 664|24.6%|
|BBC|Related topics 内的站内链接列表|907 / 1251|3.7%|
|RFI|订阅、应用推广和分享组件|292 / 435|21.7%|

合计 4,127 篇中 3,481 篇缩短，正文 7,913,757 → 5,615,252。旧 El País 全文
占节省量的大部分。新配置使用出版方 RSS 节选，不能把更短的输入当成去广告收益。
剔除该报两个主机，其他五个来源的历史正文估算减少约 17.8%。系统提示、结构化
输出、缓存价格和其他来源均未纳入。实际效果要结合后续模型调用统计复查。

## 线上实际删除比例

自 2026-12-19 23:07（北京时间）爬虫重启起记录，首日只覆盖部分时间。按爬虫收到
Hub 接收确认的本机时间统计。数据库位于运行时 DATA_PATH 下的 source_cleaning.db，
按领域和文章 UUID 去重。只存任务名、领域、UUID、接收时间、结果类别及清理前后字符数，
不存正文或网址。统计写入故障只记警告，不重试已接收的文章。

```bash
python Scripts/source_cleaning_report.py --days 7 --domain news --daily
python Scripts/source_cleaning_report.py --days 7 --matched-only
python Scripts/source_cleaning_report.py --days 14 --source elpais --end 2027-01-02
```

删除比例 =（原字符合计 − 保留字符合计）/ 原字符合计。字符按 Python len 计算，包含空白。
默认分母覆盖所有接收文章，包括无插件的来源。--matched-only 仅含任务和主机均匹配的
文章，包括未缩短及回退的文章。缩短篇数是正文实际变短的文章数。拒收、网络失败及
未提交的内容不计入。接收后判为低价值的文章仍计入。统计范围仅限提交前清理插件，
不含爬虫提取、RSS 节选或模型处理造成的长度变化，也不能直接推算费用。
