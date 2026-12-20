"""Offline RSS demonstration or explicit, bounded trial of a trusted Python config."""
import argparse
import contextlib
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
import sys


def locate_framework(config):
    roots = [Path.cwd(), Path(__file__).resolve().parent]
    if config:
        roots.insert(0, config.resolve().parent)
    for root in roots:
        for parent in (root, *root.parents):
            if (parent / "IntelligenceCrawler/CrawlPipeline.py").is_file():
                sys.path.insert(0, str(parent))
                return
    raise RuntimeError("Run from the parent of the IntelligenceCrawler directory")


def offline_config():
    return {
        "entry_points": {"demo": "https://example.org/rss"},
        "discoverer_name": "RSSDiscoverer", "discoverer_init_param": {},
        "extractor_name": "RSSExcerpt", "extractor_init_param": {},
        "d_fetcher_name": "RequestsFetcher", "d_fetcher_init_param": {"log_callback": print},
        "e_fetcher_name": "RequestsFetcher", "e_fetcher_init_param": {"log_callback": print},
        "url_filter": {"allowed_hosts": ["example.org"], "path_excludes": ["/sport/"]},
    }


def run(args):
    locate_framework(args.live)
    from IntelligenceCrawler.CrawlPipeline import build_pipeline, drive_pipeline_batch
    from IntelligenceCrawler.CrawlTrace import CrawlTrace

    config = deepcopy(runpy.run_path(str(args.live))["CRAWLER_CONFIG"]) if args.live else offline_config()
    config.update(content_handler=None, exception_handler=None)
    if args.channel:
        entries = config["entry_points"]
        if not isinstance(entries, dict) or args.channel not in entries:
            raise ValueError("Unknown named channel")
        config["entry_points"] = {args.channel: entries[args.channel]}
    for stage in ("d", "e"):
        params = config[stage + "_fetcher_init_param"]
        params["log_callback"] = lambda *_: None
        if args.live and args.proxy_env:
            params["proxy"] = os.environ[args.proxy_env]
    trace = CrawlTrace(sample_limit=0)
    pipeline = build_pipeline("trial", config, lambda *_: None, crawler_governor=None, trace=trace)
    try:
        if not args.live:
            # 运行真实的发现、去重、过滤、提取逻辑，只替换网络边界。
            body = "A synthetic report for a completely offline pipeline test. " * 6
            items = "".join(
                f"<item><title>Demo</title><link>https://example.org/{path}</link>"
                f"<content:encoded><![CDATA[<p>{body}</p>]]></content:encoded></item>"
                for path in ("news/a", "news/a", "sport/b"))
            xml = ('<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
                   f'<channel><title>Demo</title>{items}</channel></rss>').encode()
            pipeline.d_fetcher.get_content = lambda *_a, **_kw: xml

            def no_article_request(*_a, **_kw):
                raise AssertionError("RSSExcerpt should not fetch an article page")

            pipeline.e_fetcher.get_content = no_article_request
        drive_pipeline_batch(pipeline, config, max_articles=args.limit)
        rows = []
        for _, _, result in pipeline.contents:
            body = result.markdown_content.strip()
            rows.append(dict(chars=len(body), title_present=bool(result.metadata.get("title")),
                             date_present=bool(result.metadata.get("date")),
                             excerpt=result.metadata.get("content_kind") == "rss_excerpt",
                             ends_in_ellipsis=body.endswith(("...", "…")), error=bool(result.error)))
        return dict(mode="live" if args.live else "offline", trace=trace.snapshot(), articles=rows)
    finally:
        pipeline.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, metavar="TRUSTED_CONFIG.py")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--channel", help="One entry_points dictionary key")
    parser.add_argument("--proxy-env", help="Environment variable containing the proxy URL")
    args = parser.parse_args()
    if not args.live and (args.channel or args.proxy_env):
        parser.error("--channel and --proxy-env require --live")
    # 第三方组件会打印代理、URL 及退出日志。只向 stdout 发送汇总。
    stdout = sys.stdout
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        try:
            report = run(args)
        except Exception as exc:
            print(f"Trial failed: {type(exc).__name__}", file=sys.stderr)
            return 1
    print(json.dumps(report, ensure_ascii=False), file=stdout, flush=True)
    return 0 if any(a["chars"] and not a["error"] for a in report["articles"]) else 2


if __name__ == "__main__":
    code = main()
    # 退出时 BrowserMonitor 的诊断单独进入 stderr，stdout 保持为单个 JSON。
    sys.stdout = sys.stderr
    raise SystemExit(code)
