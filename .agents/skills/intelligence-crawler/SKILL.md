---
name: intelligence-crawler
description: 使用、调试和扩展 IntelligenceCrawler Python 爬虫框架。适用于 CrawlPipeline 独立运行、CrawlerPlayground 配置往返、RSS 与列表发现、Playwright Action、正文截断、爬虫治理、采集量异常、来源清理插件和回归测试。新增或修改 IIS 媒体配置时配合 iis-crawler-source 使用。
---

# IntelligenceCrawler

先定位目标项目中的 `IntelligenceCrawler/CrawlPipeline.py`，阅读适用的 AGENTS.md 和框架 README。以下命令从包含 IntelligenceCrawler 的父目录执行。独立仓库也可以从父目录运行。使用项目已有 Python 环境，先检查工作树和子模块状态。

## 按任务选入口

- **理解或调用框架**。先运行下方离线示例，再读[管线与扩展](references/pipeline.md)。独立调用不需要启动 IIS、数据库或调度器。
- **查某个源或新接媒体**。先通过 `ProjectCatalog.scan_crawler_catalog` 和任务导入定位配置。IIS 内还要读框架目录的 `skill/SKILL.md`（iis-crawler-source），按其中的配置契约和验证步骤操作。任务名不一定等于文件名。
- **没采到、只采到摘要、页面交互失效、清理后内容过短**。按[故障定位](references/diagnosis.md)逐步核对同一 URL。先判断是旧 RSS 流程还是通用管线。
- **新组件、配置参数、界面与生产不一致**。读[管线与扩展](references/pipeline.md)，把语义写在共享组件里，同时检查预览、生成文件、正式执行三条路径。

## 从离线到实测

随技能提供的 [trial.py](scripts/trial.py) 默认使用合成 RSS，替换网络边界，运行真实管线。若技能安装在其他路径，将下方脚本路径替换为 SKILL.md 同级的 scripts/trial.py。

```bash
trial=IntelligenceCrawler/skills/intelligence-crawler/scripts/trial.py
python "$trial"
```

预期有一条正文、一条路径拒绝。stdout 为 JSON，关注 trace.counters、trace.rejections 和 articles 的长度、标题、日期、节选标记。退出码 2 表示未产出非空内容，1 表示执行异常。不得单凭成功计数断言获得完整正文。

仅对已审查的可信 Python 配置显式使用联网模式。例如在 IIS 中试跑一个栏目：

```bash
python "$trial" --live CrawlTasks/news/crawler_config_elpais.py --channel 最新消息 --limit 2
```

配置模块和自定义 hook 会执行代码。脚本禁用两种 handler，不使用生产治理器，不注入 IIS 生产代理。需要相同代理时可传 `--proxy-env HTTPS_PROXY` 指定已设置的环境变量名。不要输出凭据、完整请求头或原始日志。默认最多取 3 篇，可选 1–5 篇。限制作用于去重后的候选，早于 URL 过滤；发现阶段仍会访问所选栏目。单站点优先指定 --channel 限制范围。

仅访问公开允许的内容。不得绕过付费墙、登录、验证码和访问控制。遇到涉及订购、合同或账户授权的交互先停下核实。重启爬虫、启用来源、向生产提交或批量重放须有用户明确授权。区分代码验证、线上部署和真实接收结果。

## 交付证据

报告实际测试的栏目、发现数、去重数、拒绝原因、提取数、正文质量和未验证项。指出试跑是否禁用了提交、是否重启、历史状态是否保留。IIS 中修改框架时先提交子模块，再提交主库指针及关联文件；保留其他工作区改动。
