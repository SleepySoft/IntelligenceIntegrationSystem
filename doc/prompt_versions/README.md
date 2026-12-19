# Event V4 Prompt 与历史评估

本目录保存当前 Event V4 Prompt 的**最终完整文本**及历史生产对比报告。

## 目录

- [`prompts/`](prompts/)：`PromptCatalog` 完成全部章节拼装后的新闻 v48 / v54 / v55 静态文本；
  [`MANIFEST.md`](prompts/MANIFEST.md) 记录协议、抽样状态、长度和 SHA-256。
- [`reports/`](reports/)：各轮设计、灰度和生产评估报告，按日期及版本命名。

2026-12-19 起，新闻正式使用 v55，按 2% 抽样对比 v48，每日最多 10 篇。
行业正式使用 v9，按 5% 抽样对比 v2，每日最多 5 篇。两域均用同客户端、同模型，
按实验 ID 独立计数。新闻 v55 的 R1 展示字段长度容差同步用于归档，v48 仍按严格协议校验。

运行 `python Scripts/news_v55_shadow_report.py` 或 `python Scripts/industry_v9_shadow_report.py`
查看当前实验。加 `--previous` 查看切换前的同组对比。

新闻 v54 保留供手工对比。v48 / v54 / v55 的 system prompt
保持静态，正文、当前日期及相似消息由独立 user message 在请求时注入，以维持前缀缓存命中。
旧版本的可执行构造器和静态文本已经清理；`reports/` 继续保留其设计和灰度结论作为历史依据。

2026-10-25 的 31 篇 DeepSeek 离线实验进一步比较了 v48 单阶段与“事实召回→规范编码”
两阶段。两阶段在配对成功样本中表现出更高的实体、角色和时间保留趋势，但最终成功率
93.5%→64.5%、首过率 58.1%→25.8%、全链路 Token 增加 45.0%，不能直接生产化。下一轮
应先引入人工核心标注、参与者守恒校验和困难样本条件触发；该实验未改变当时的 v48 生产目录。

参见[新闻 v54 / 行业 v8 的影子实验说明](reports/20261213_dual_domain_prompt_shadow.md)。

## 更新规则

新闻 Prompt 的实现位于 `IntelligenceDomains/news/`，通过 `prompts_event_v4.py` 导出。修改新闻 Prompt 后
执行：

```bash
python Scripts/export_prompt_versions.py
python Scripts/export_prompt_versions.py --check
pytest -q Test/test_prompt_exports.py Test/test_prompt_protocols.py
```

不要直接编辑 `prompts/vNN.txt`、`prompts/MANIFEST.md` 或 `prompts/manifest.json`。
回归测试会检查提交的完整文本是否与运行时目录逐字一致。

## 报告索引

- [v41 / v42 真实模型对比](reports/20261012_prompt_v41_v42_comparison.md)
- [v43 生产评估](reports/20261014_prompt_v43_production_eval.md)
- [v49 独立精简设计与首轮结果](reports/20261020_prompt_v49_compaction.md)
- [v50 角色白名单灰度](reports/20261020_prompt_v50_role_guard_gray.md)
- [v51 单变量压缩灰度](reports/20261021_prompt_v51_role_compaction_gray.md)
- [v52 灰度设计](reports/20261021_prompt_v52_gray_design.md)
- [v48 / v52 完整生产灰度分析](reports/20261024_prompt_v48_v52_gray_analysis.md)
- [v53 完整度优先的收敛设计](reports/20261024_prompt_v53_converged_design.md)
- [v48 / v53 生产灰度首检查点](reports/20261024_prompt_v48_v53_first_checkpoint.md)
- [DeepSeek 单阶段与召回—编码两阶段离线实验](reports/20261025_deepseek_recall_two_stage_experiment.md)
- [Industry v2 跨类型价值校准灰度](reports/20261028_industry_prompt_v2_gray_design.md)
- [Industry v4/v6 Shadow 评估与后续 A/A 回看](reports/20261112_industry_v4_v6_shadow_evaluation.md)
- [Industry v2/v2 A/A 稳定性基线与跨实验联合解释](reports/20261112_industry_v2_aa_stability.md)
- [Industry v7 输出可靠性三臂 Shadow 设计](reports/20261123_industry_prompt_v7_output_reliability.md)
