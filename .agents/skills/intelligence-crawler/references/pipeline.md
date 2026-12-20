# 运行和扩展

## 最小调用

在框架父目录运行，config 为已审查的扁平 CRAWLER_CONFIG。脚本和测试应使用副本，避免嵌套参数污染下一轮。

```python
from copy import deepcopy
from IntelligenceCrawler.CrawlPipeline import build_pipeline, drive_pipeline_batch
from IntelligenceCrawler.CrawlTrace import CrawlTrace

def preview(config):
    cfg = deepcopy(config)
    cfg.update(content_handler=None, exception_handler=None)
    trace = CrawlTrace(sample_limit=0)
    pipeline = build_pipeline("preview", cfg, lambda *_: None, crawler_governor=None, trace=trace)
    try:
        drive_pipeline_batch(pipeline, cfg, max_articles=3)
        return trace.snapshot(), [(group, len(result.markdown_content))
                                  for url, group, result in pipeline.contents]
    finally:
        pipeline.shutdown()
```

`drive_pipeline_batch` 管理单批生命周期，开始发现时重置上一批计数。长期任务可复用管线，任务最终停止时执行 shutdown。手工分阶段调试时将阶段包在 `with pipeline.lifecycle():` 内。不要丢弃 stop_event、提前关闭共享 fetcher 或跨线程直接操作页面。

## 数据路径

|调整目标|入口与验证|
|---|---|
|下载、代理、渲染和交互|Fetcher.py 的 fetcher_factory、get_content 和 Playwright worker。区分初始化参数和每次请求 kwargs。用本地样本或假页面验证超时、释放和重试。|
|栏目与链接|Discoverer.py 的 discoverer_factory、discover_channels、get_articles_for_channel。分别测空源、重复链接和缺失元数据。|
|过滤|URLFilter.py 的 evaluate_article_url。声明规则先执行，自定义 article_filter 再执行。两者都需通过。URL 样例包含允许项和逐类拒绝项。|
|正文和元数据|Extractor.py 的 extractor_factory、IExtractor.extract 与 ExtractionResult。比较正文、日期、作者、标题、error。日期缺失保留未知。|
|配置与界面|CrawlerPlayground.py 的组件 get_config / set_config、各 Worker、FullTrialWorker，PlaygroundConfigState.py 的 capture / merge，CrawlerCodeGenerator.py。|
|执行与统计|CrawlPipeline.py 负责去重、分组、限量和回调。CrawlTrace.py 提供单轮计数和拒绝原因。CrawlerGovernanceCore.py 持久化生产状态。|

## 变更检查

1. 沿 factory → 组件 → Pipeline → Playground Worker 查清同一参数的处理。使用既有扁平配置，保留不受 UI 管理的嵌套选项及 callable。运行时仅由任务注入提交回调。
2. 在组件实现行为，UI 控件只投影自身状态。新增或变更可选参数需验证默认行为兼容，加载不修改后保存，以及只改一个字段后保存。生成文件重新执行并比较实际行为。模块级可序列化函数避免闭包。
3. 参考 tests/test_pipeline_lifecycle.py、test_url_filter_and_trace.py、test_playground_ui_roundtrip.py、test_playground_config_roundtrip.py。用固定输入测异常路径，不依赖实时页面。
4. 在框架父目录执行 `python -m pytest -q IntelligenceCrawler/tests`。IIS 集成再运行相关 Test 用例和 `python Scripts/deployment_preflight.py --component crawler`。无图形桌面时可设置 `QT_QPA_PLATFORM=offscreen`。
