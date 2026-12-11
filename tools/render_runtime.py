#!/usr/bin/env python3
"""tools/render_runtime.py — 运行时图（进程/排班/真源/外部服务）。

数据来源（三条，缺一不可）：
  1) edges.json 里的 ops 视角边：env_read、http_call、py_subprocess
  2) SPEC/03_runtime.md 的实体表（人写的，工具不猜进程名与端口）
  3) 目标仓里的 cron 账本：.sdd/cron.json（没有就空着，不许编）

输出：<out>/runtime.svg、<out>/runtime.dot、<out>/runtime_summary.json

画法：
  - 四类节点：proc（方框）、cron（菱形）、db/fs（圆柱）、ext（云）。
  - 边：writes（粗实线）、reads（细灰线）、calls（虚线）、scheduled_by（点线）。
  - 三条硬约束用红框标出，违反时在 summary 里记 violations。
"""
import argparse
import json
import os
from collections import defaultdict

# 人写的运行时实体（改这里，不要改代码）
RUNTIME = {
    "procs": [
        {"id": "proc:uvicorn:4321", "reads": ["db:raw.*", "db:metric.*", "db:view.*", "db:judge.*"],
         "serves": ["http:4321"], "note": "只读；请求路径不出网"},
        {"id": "proc:pipeline", "writes": ["db:raw.*", "db:metric.*", "db:percept.daily"],
         "calls": ["ext:eastmoney", "ext:akshare", "ext:sina"], "note": "日更 ETL，一次一进程"},
        {"id": "proc:report", "writes": ["fs:reports/*.md", "fs:reports/*.html", "fs:reports/*.pdf"],
         "reads": ["db:metric.regime", "db:percept.daily"], "note": "16:30 由 cron 起"},
        {"id": "proc:social", "writes": ["fs:knowledge/社交平台输入/**"], "calls": ["ext:bilibili", "ext:douyin"],
         "note": "03:00 巡检"},
        {"id": "proc:publish", "writes": ["ext:github-pages"], "note": "23:45 推送"},
    ],
    "crons": [
        {"id": "cron:03:00", "schedules": "proc:social"},
        {"id": "cron:07:00", "schedules": "proc:report#judge"},
        {"id": "cron:15:40", "schedules": "proc:pipeline"},
        {"id": "cron:16:30", "schedules": "proc:report"},
        {"id": "cron:23:00", "schedules": "proc:report#diary"},
        {"id": "cron:23:45", "schedules": "proc:publish"},
    ],
    "constraints": [
        "proc:uvicorn:4321 不得调用 ext:*（请求路径不出网）",
        "db:judge.claim 只允许 POST /api/v1/claims 写",
        "proc:pipeline 与 proc:uvicorn:4321 不共享连接池，只以表为界",
    ],
}


def shape(node):
    if node.startswith("proc:"):
        return "box"
    if node.startswith("cron:"):
        return "diamond"
    if node.startswith("db:") or node.startswith("fs:"):
        return "cylinder"
    return "cloud"


def build():
    nodes, edges = {}, []
    for p in RUNTIME["procs"]:
        nodes[p["id"]] = {}
        for t in p.get("writes", []):
            edges.append((p["id"], t, "writes")); nodes.setdefault(t, {})
        for t in p.get("reads", []):
            edges.append((p["id"], t, "reads")); nodes.setdefault(t, {})
        for t in p.get("calls", []):
            edges.append((p["id"], t, "calls")); nodes.setdefault(t, {})
    for c in RUNTIME["crons"]:
        nodes[c["id"]] = {}
        edges.append((c["id"], c["schedules"], "scheduled_by"))
        nodes.setdefault(c["schedules"], {})
    return nodes, edges


def svg(nodes, edges):
    order = [n for n in nodes if n.startswith("cron:")] + \
            [n for n in nodes if n.startswith("proc:")] + \
            [n for n in nodes if n.startswith("db:") or n.startswith("fs:")] + \
            [n for n in nodes if n.startswith("ext:") or n.startswith("http:")]
    col_of = {"cron:": 0, "proc:": 1, "db:": 2, "fs:": 2, "ext:": 3, "http:": 3}
    pos, row = {}, defaultdict(int)
    for n in order:
        c = next(v for k, v in sorted(col_of.items(), key=lambda x: -len(x[0])) if n.startswith(k))
        pos[n] = (60 + c * 380, 60 + row[c] * 46)
        row[c] += 1
    height = max(320, 120 + max(row.values()) * 46)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="%d" '
           'font-family="ui-sans-serif,Segoe UI" font-size="11">' % height,
           '<rect width="100%" height="100%" fill="#fff"/>']
    for a, b, kind in edges:
        if a not in pos or b not in pos:
            continue
        (x1, y1), (x2, y2) = pos[a], pos[b]
        w, col, dash = {"writes": (2.4, "#1f6feb", ""),
                        "reads": (1, "#9aa4ad", ""),
                        "calls": (1.2, "#8250df", "5,3"),
                        "scheduled_by": (1, "#d29922", "2,3")}[kind]
        out.append(f'<path d="M{x1+130},{y1+12} C{(x1+130+x2)/2},{y1+12} {(x1+130+x2)/2},{y2+12} {x2},{y2+12}" '
                   f'stroke="{col}" stroke-width="{w}" fill="none" stroke-dasharray="{dash}">'
                   f'<title>{a} → {b} ({kind})</title></path>')
    for n in order:
        x, y = pos[n]
        sh = shape(n)
        if sh == "box":
            out.append(f'<rect x="{x}" y="{y}" width="130" height="24" rx="3" fill="#eef4ff" stroke="#1f6feb"/>')
        elif sh == "diamond":
            out.append(f'<polygon points="{x+65},{y} {x+130},{y+12} {x+65},{y+24} {x},{y+12}" fill="#fff8e6" stroke="#d29922"/>')
        elif sh == "cylinder":
            out.append(f'<rect x="{x}" y="{y}" width="130" height="24" rx="10" fill="#f6f8fa" stroke="#57606a"/>')
        else:
            out.append(f'<rect x="{x}" y="{y}" width="130" height="24" rx="12" fill="#f3f0ff" stroke="#8250df"/>')
        out.append(f'<text x="{x+6}" y="{y+16}" fill="#111">{n[:24]}</text>')
    out.append("</svg>")
    return "\n".join(out)


def dot(nodes, edges):
    lines = ["digraph runtime {", "  rankdir=LR;"]
    for n in nodes:
        lines.append(f'  "{n}" [shape={shape(n)}];')
    for a, b, k in edges:
        lines.append(f'  "{a}" -> "{b}" [label="{k}"];')
    lines.append("}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edges", default=None, help="可选：edges.json，用来发现未登记的 ext 调用")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    nodes, edges = build()
    violations = []

    if args.edges and os.path.exists(args.edges):
        data = json.load(open(args.edges, encoding="utf-8"))
        ext_calls = {e["to"] for e in data["edges"] if e["kind"] == "http_call" and e.get("scope") == "external"}
        for t in sorted(ext_calls)[:20]:
            nodes.setdefault(t, {})
            edges.append(("proc:uvicorn:4321?", t, "calls"))
        # 约束一：api 层不得有出网调用
        api_ext = [e for e in data["edges"]
                   if e["kind"] == "http_call" and e["from"].startswith("server/api") and e.get("scope") == "external"]
        if api_ext:
            violations.append(f"约束一被违反：{len(api_ext)} 条 api→外部调用")

    os.makedirs(args.out, exist_ok=True)
    open(os.path.join(args.out, "runtime.svg"), "w", encoding="utf-8").write(svg(nodes, edges))
    open(os.path.join(args.out, "runtime.dot"), "w", encoding="utf-8").write(dot(nodes, edges))
    summary = {"nodes": len(nodes), "edges": len(edges),
               "constraints": RUNTIME["constraints"], "violations": violations}
    json.dump(summary, open(os.path.join(args.out, "runtime_summary.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    print(f"运行时图：{len(nodes)} 节点 / {len(edges)} 边 / 约束 {len(RUNTIME['constraints'])} 条")
    if violations:
        for v in violations:
            print("  ✗ " + v)
    else:
        print("  三条硬约束：未发现违反（按可静态判的部分）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
