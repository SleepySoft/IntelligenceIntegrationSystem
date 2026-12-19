"""从实体图 JSON 导出高频未解析节点及关系证据，供人工或离线 AI 复核。"""
import argparse
from collections import defaultdict
import json
from pathlib import Path


def review_items(graph, min_articles=3):
    nodes = {item["id"]: item for item in graph["nodes"]}
    evidence = defaultdict(list)
    for edge in graph["edges"]:
        for side, other in (("source", "target"), ("target", "source")):
            neighbor = nodes[edge[other]]
            evidence[edge[side]].append({
                "side": side, "predicate": edge["predicate"], "neighbor": neighbor["name"],
                "neighbor_id": neighbor["id"], "support": edge["support"],
            })
    for node in sorted(nodes.values(), key=lambda n: -n["article_count"]):
        if (node["identity_kind"] != "surface" or node["article_count"] < min_articles
                or node["type"] not in {"organization", "person", "geopolitical_entity", "location"}):
            continue
        yield {key: node.get(key) for key in ("id", "name", "type", "country_code", "article_count")} | {
            "relations": sorted(evidence[node["id"]], key=lambda e: -e["support"])[:6],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path, help="完整 entity-graph 接口返回的 JSON")
    parser.add_argument("--min-articles", type=int, default=3)
    parser.add_argument("--limit", type=int, default=0, help="按关联文章数取前 N 个，0 表示全部")
    args = parser.parse_args()
    if args.min_articles < 1 or args.limit < 0:
        parser.error("min-articles 应为正整数，limit 不能为负")
    payload = json.loads(args.graph.read_text(encoding="utf-8"))
    for index, item in enumerate(review_items(payload, args.min_articles)):
        if args.limit and index >= args.limit:
            break
        print(json.dumps(item, ensure_ascii=False))
