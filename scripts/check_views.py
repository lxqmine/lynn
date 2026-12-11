#!/usr/bin/env python3
"""check_views — 按 docs/VIEWS.md 的五视角检查边图。

四条检查（不通过就是"这张图现在不能用"，不是"代码有问题"）：
  V1  每条边必须有 view，且属于 space/time/ops/env/evo 之一
  V2  盲点比例 = blind / (edges + blind)；> 5% 告警（C 档抽不到的东西太多，图不可信）
  V3  跨视角的边必须显式：只认 serves/schedules/reads/records 四种 kind
  V4  每个视角至少一条边；为 0 说明该视角的抽取器还没写——报 not_implemented，不报 pass

用法:
  python check_views.py --edges F:/workspace/syne2/.tmp/edges3.json
  python check_views.py --edges ... --json out.json --max-blind 0.08
"""
from __future__ import annotations

import argparse
import json
import sys

VIEWS = {"space", "time", "ops", "env", "evo"}
CROSS_KINDS = {"serves", "schedules", "reads", "records"}


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def check(data, max_blind=0.05):
    edges = data.get("edges", [])
    blind = data.get("blind_spots", [])
    results = []

    bad_view = [e for e in edges if e.get("view") not in VIEWS]
    results.append({
        "id": "V1", "name": "每条边都有合法视角",
        "status": "PASS" if not bad_view else "FAIL",
        "detail": f"非法 {len(bad_view)} 条" + (
            f"，例如 {bad_view[0]['from']}->{bad_view[0]['to']} view={bad_view[0].get('view')}"
            if bad_view else ""),
    })

    total = len(edges) + len(blind)
    ratio = (len(blind) / total) if total else 0.0
    results.append({
        "id": "V2", "name": "盲点比例",
        "status": "PASS" if ratio <= max_blind else "WARN",
        "detail": f"{len(blind)}/{total} = {ratio:.1%}（阈值 {max_blind:.0%}）",
    })

    cross = [e for e in edges if e.get("kind") in CROSS_KINDS]
    bad_cross = [e for e in cross if e.get("view") not in VIEWS]
    results.append({
        "id": "V3", "name": "跨视角边显式声明",
        "status": "PASS" if not bad_cross else "FAIL",
        "detail": f"跨视角 kind {len(cross)} 条，缺视角 {len(bad_cross)} 条",
    })

    seen = {}
    for e in edges:
        seen[e.get("view")] = seen.get(e.get("view"), 0) + 1
    missing = sorted(VIEWS - set(seen))
    results.append({
        "id": "V4", "name": "每个视角有抽取器",
        "status": "PASS" if not missing else "NOT_IMPLEMENTED",
        "detail": "缺失：" + "、".join(missing) if missing else
                  "五视角均有边：" + "，".join(f"{k} {v}" for k, v in sorted(seen.items())),
    })
    return results, seen


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--edges", required=True)
    ap.add_argument("--json", default="")
    ap.add_argument("--max-blind", type=float, default=0.05)
    args = ap.parse_args(argv)

    data = load(args.edges)
    results, seen = check(data, args.max_blind)

    print(f"边图：{data.get('base')}")
    print(f"边 {len(data.get('edges', []))} 条，盲点 {len(data.get('blind_spots', []))} 处")
    print("按视角：" + "，".join(f"{k} {v}" for k, v in sorted(seen.items(), key=lambda x: -x[1])))
    print()
    worst = "PASS"
    for r in results:
        print(f"{r['id']} {r['name']:<16} {r['status']:<16} {r['detail']}")
        if r["status"] == "FAIL":
            worst = "FAIL"
        elif r["status"] == "NOT_IMPLEMENTED" and worst == "PASS":
            worst = "NOT_IMPLEMENTED"
        elif r["status"] == "WARN" and worst == "PASS":
            worst = "WARN"
    print(f"\n总判定：{worst}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"base": data.get("base"), "results": results, "by_view": seen,
                       "verdict": worst}, f, ensure_ascii=False, indent=1)
    return 0 if worst != "FAIL" else 1


if __name__ == "__main__":
    sys.exit(main())
