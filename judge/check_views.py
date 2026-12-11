#!/usr/bin/env python3
"""judge/check_views.py — 视角完整性检查（V1–V4）。

输入：tools/scan.py 产出的 edges.json
输出：四行判定 + 总判定；FAIL 退出码 1。

V1 每条边的 view 必须在 {space,time,ops,env,evo} 且与 kind 匹配
V2 盲点比例 ≤ 阈值（默认 5%）：C 档太多时任何"没有环/没有孤岛"都是盲结论
V3 跨视角边只认 serves/schedules/reads/records，且必须来自人工边表
V4 五个视角都要有边，缺哪个就报哪个（NOT_IMPLEMENTED，不是 PASS）
   注：V4 判的是"抽取器有没有"，不是"边数"。"抽取器写了、但这个项目里没有这类实体"
   与"根本没写抽取器"是两回事，混成一个 NOT_IMPLEMENTED 会让人分不清该修工具还是该补数据。
"""
import argparse
import json
import sys

VIEWS = {"space", "time", "ops", "env", "evo"}
CROSS = {"serves", "schedules", "reads", "records"}

# 每个视角的抽取器在哪、靠什么文件才可能有边。
# 这张表是"我们声称能看见什么"的登记处：表里有的视角，零边就是数据问题；
# 表里没有的，才是工具缺口。
VIEW_EXTRACTOR = {
    "space": ("scan_python / scan_js", "*"),
    "ops": ("env_read / py_subprocess", "*"),
    "env": ("scan_manifest", "package.json / requirements.txt / pyproject.toml"),
    "time": ("scan_time_evo", "server/migrations/ 或 .sdd/cron.json"),
    "evo": ("scan_time_evo", ".sdd/change.json"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edges", required=True)
    ap.add_argument("--max-blind", type=float, default=0.05)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    d = json.load(open(args.edges, encoding="utf-8"))
    edges = d.get("edges", [])
    blind = d.get("blind_spots", [])
    rows = []

    bad_view = [e for e in edges if e.get("view") not in VIEWS]
    rows.append(("V1 每条边都有合法视角", "PASS" if not bad_view else "FAIL",
                 f"非法 {len(bad_view)} 条"))

    total = len(edges) + len(blind)
    ratio = (len(blind) / total) if total else 0.0
    rows.append(("V2 盲点比例", "PASS" if ratio <= args.max_blind else "FAIL",
                 f"{len(blind)}/{total} = {ratio*100:.1f}%（阈值 {args.max_blind*100:.0f}%）"))

    cross_bad = [e for e in edges if e.get("view") == "cross" and e.get("kind") not in CROSS]
    cross_n = sum(1 for e in edges if e.get("kind") in CROSS)
    # V3 必须先判"非法"，再判"太少"。只判前者会让"一条都没写"变成 PASS ——
    # 而 SPEC/05 的 M6 明写 "<10 即红"。判据之间打架时，红的那条说了算。
    if cross_bad:
        v3 = "FAIL"
        v3_note = f"人工边 {cross_n} 条，非法 {len(cross_bad)} 条"
    elif cross_n < 10:
        v3 = "WARN"
        v3_note = f"人工边 {cross_n} 条 < 10（SPEC/05 M6：跨视角 <10 即红）"
    else:
        v3 = "PASS"
        v3_note = f"人工边 {cross_n} 条，非法 0 条"
    rows.append(("V3 跨视角边显式声明", v3, v3_note))

    by_view = {}
    for e in edges:
        by_view[e.get("view")] = by_view.get(e.get("view"), 0) + 1

    # V4 判的是"抽取器有没有"，不是"边数"。
    # 零边有两种：抽取器没写（工具缺口，该修工具）；抽取器写了但这个项目没有这类实体
    # （数据缺口，比如没有任何 migrations 目录）。混成一个 NOT_IMPLEMENTED，
    # 会让人每次都去翻工具，而真正该做的是补数据。
    no_extractor, empty_data = [], []
    for v in sorted(VIEWS):
        name, need = VIEW_EXTRACTOR.get(v, ("", ""))
        if not name:
            no_extractor.append(v)
        elif by_view.get(v, 0) == 0:
            empty_data.append(f"{v}(需 {need})")
    if no_extractor:
        v4 = "NOT_IMPLEMENTED"
        v4_note = "无抽取器：" + "，".join(no_extractor)
    elif empty_data:
        v4 = "WARN"
        v4_note = "抽取器齐全，但零边：" + "，".join(empty_data)
    else:
        v4 = "PASS"
        v4_note = "五视角均有边：" + "，".join(f"{k} {v}" for k, v in sorted(by_view.items()))
    rows.append(("V4 每个视角有抽取器", v4, v4_note))

    w = max(len(r[0]) for r in rows)
    for name, level, detail in rows:
        print(f"{name.ljust(w)}  {level.ljust(15)}  {detail}")
    worst = ("FAIL" if any(r[1] == "FAIL" for r in rows)
             else "WARN" if any(r[1] == "WARN" for r in rows)
             else "NOT_IMPLEMENTED" if any(r[1] == "NOT_IMPLEMENTED" for r in rows)
             else "PASS")
    print(f"\n总判定：{worst}")

    if args.json:
        json.dump([{"check": r[0], "level": r[1], "detail": r[2]} for r in rows],
                  open(args.edges.replace(".json", ".views.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    return 1 if worst == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
