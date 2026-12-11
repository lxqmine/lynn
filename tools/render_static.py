#!/usr/bin/env python3
"""tools/render_static.py — 静态结构图（空间视角，模块级）。

输入：tools/scan.py 产出的 edges.json
输出：<out>/static.svg 与 <out>/static.dot，以及 <out>/static_summary.json

画法（与 SPEC/02_graph.md 一致）：
  - 默认只画 internal 边，外部包折叠成一个节点 external。
  - 布局：按模块路径的目录分列（越上层越左），不做力导向（力导向图不可复算）。
  - 线型：A 档实线、B 档虚线、人工边点线。
  - 标注：环用红色节点；孤岛（入度 0 且出度 >0）用橙色；扇出 >15 用粗框。
  - 每条边带 <title>evidence</title>，鼠标悬停能看到是哪一行。
"""
import argparse
import json
import os
from collections import Counter, defaultdict
from xml.sax.saxutils import escape


def pkg_of(n):
    """package 级聚合：app/core/config → app:core；db:raw.quote → db；external:x → external。"""
    if n.startswith("external:") or n == "external":
        return "external"
    if n.startswith("db:"):
        return "db"
    parts = n.split("/")
    if len(parts) >= 2:
        return parts[0] + ":" + parts[1]
    return parts[0]


def load_edges(path):
    data = json.load(open(path, encoding="utf-8"))
    return data


def build_graph(data, focus, granularity="module"):
    edges = data["edges"]
    if focus == "internal":
        edges = [e for e in edges if e.get("scope") == "internal"]
    edges = [e for e in edges if e.get("view") == "space"]
    if granularity == "package":
        agg = {}
        for e in edges:
            a, b = pkg_of(e["from"]), pkg_of(e["to"] if e.get("scope") == "internal" else "external")
            if a == b:
                continue
            key = (a, b, e["kind"])
            if key in agg:
                agg[key]["hits"] += e.get("hits", 1)
            else:
                agg[key] = dict(e, **{"from": a, "to": b})
        edges = list(agg.values())
    nodes = set()
    for e in edges:
        nodes.add(e["from"])
        nodes.add(e["to"] if e.get("scope") == "internal" else "external")
    return edges, nodes


def group_of(node):
    """列分组：只分少数几列，避免 15 列把字压成 5px。
    app / tests / db / fs(文件系统) / node(前端外部) / external / public / 其余=roots。"""
    head = node.split(":")[0].split("/")[0]
    if head in ("app", "tests", "db", "fs", "node", "external", "public"):
        return head
    return "roots"


def detect_cycles(edges):
    adj = defaultdict(list)
    for e in edges:
        adj[e["from"]].append(e["to"])
    color, stack, cycles = {}, [], []
    def dfs(u):
        color[u] = 1
        stack.append(u)
        for v in adj.get(u, []):
            if color.get(v) == 1:
                i = stack.index(v) if v in stack else 0
                cycles.append(stack[i:] + [v])
            elif not color.get(v):
                dfs(v)
        stack.pop()
        color[u] = 2
    for n in list(adj):
        if not color.get(n):
            dfs(n)
    return cycles


def svg(nodes, edges, cycles, fan_out, orphans, fan_in=None, cuts=None, width=None):
    groups = defaultdict(list)
    for n in sorted(nodes):
        groups[group_of(n)].append(n)
    col_w, row_h, pad, lab_w = 260, 20, 30, 168
    pos, col = {}, {}
    max_rows = 0
    for gi, (g, items) in enumerate(sorted(groups.items())):
        max_rows = max(max_rows, len(items))
        for ri, n in enumerate(items):
            pos[n] = (pad + gi * col_w, pad + ri * row_h)
            col[n] = gi
    ncol = max(1, len(groups))
    width = width or (pad * 2 + ncol * col_w)
    height = max(240, pad * 2 + max_rows * row_h + 24)
    cyc = {n for c in cycles for n in c}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'font-family="ui-sans-serif,Segoe UI" font-size="9">']
    out.append('<rect width="100%" height="100%" fill="#fff"/>')
    hidden = 0
    for e in edges:
        a = pos.get(e["from"])
        b = pos.get(e["to"] if e.get("scope") == "internal" else "external")
        if not a or not b:
            continue
        if col[e["to"] if e.get("scope") == "internal" else "external"] <= col[e["from"]]:
            hidden += 1  # 反向边不画线，避免左侧回流糊成一团；数目进 summary
            continue
        dash = {"A": "", "B": '5,3', "manual": "2,2"}.get(e.get("precision", "A"), "")
        color = "#c9d1d9" if e.get("precision") == "A" else "#9aa7b3"
        out.append(f'<line x1="{a[0]+lab_w}" y1="{a[1]+6}" x2="{b[0]-6}" y2="{b[1]+6}" '
                   f'stroke="{color}" stroke-width="1" stroke-dasharray="{dash}">'
                   f'<title>{escape(e["kind"] + " · " + str(e.get("evidence","")) + " · hits=" + str(e.get("hits",1)))}</title></line>')
    for g, items in sorted(groups.items()):
        x0 = pad + list(sorted(groups)).index(g) * col_w
        out.append(f'<text x="{x0}" y="{pad-10}" fill="#6b7580" font-weight="600">{escape(g)}</text>')
    for n in sorted(nodes):
        x, y = pos[n]
        color = "#e5534b" if n in cyc else ("#d29922" if n in orphans else "#1f6feb")
        fi = (fan_in or {}).get(n, 0)
        r = 3 + min(6, fi ** 0.5 * 1.6)  # 半径按扇入，借 import-atlas 的编码
        if cuts and n in cuts:
            r += 1.5
        short = n.split(":")[-1] if ":" in n else n
        out.append(f'<circle cx="{x+4}" cy="{y+6}" r="{r}" fill="{color}">'
                   f'<title>{escape(n + " · 出度 " + str(fan_out.get(n,0)))}</title></circle>')
        out.append(f'<text x="{x+14}" y="{y+9}" fill="#111">{escape(short[:44])}</text>')
    out.append("</svg>")
    return "\n".join(out), hidden


def articulation(nodes, edges):
    """割点（关节节点）：移除后连通分量变多的点。借 archsight 的思路，非力导向、可复算。"""
    adj = defaultdict(set)
    for e in edges:
        a, b = e["from"], e["to"]
        if a == b:
            continue
        adj[a].add(b)
        adj[b].add(a)
    disc, low, parent = {}, {}, {}
    cuts, timer = set(), [0]

    def dfs(u):
        disc[u] = low[u] = timer[0]
        timer[0] += 1
        kids = 0
        for v in adj[u]:
            if v not in disc:
                parent[v] = u
                kids += 1
                dfs(v)
                low[u] = min(low[u], low[v])
                if parent.get(u) is None and kids > 1:
                    cuts.add(u)
                if parent.get(u) is not None and low[v] >= disc[u]:
                    cuts.add(u)
            elif v != parent.get(u):
                low[u] = min(low[u], disc[v])

    for n in nodes:
        if n not in disc:
            dfs(n)
    return cuts


def dot(nodes, edges):
    lines = ["digraph static {", "  rankdir=LR; node [shape=box,fontsize=9];"]
    for n in sorted(nodes):
        lines.append(f'  "{n}";')
    for e in edges:
        tgt = e["to"] if e.get("scope") == "internal" else "external"
        style = ' style=dashed' if e.get("precision") == "B" else ""
        lines.append(f'  "{e["from"]}" -> "{tgt}" [label="{e["kind"]}"{style}];')
    lines.append("}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edges", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--focus", default="internal", choices=["internal", "all"])
    ap.add_argument("--granularity", default="module", choices=["module", "package"])
    args = ap.parse_args()

    data = load_edges(args.edges)
    edges, nodes = build_graph(data, args.focus, args.granularity)
    fan_out = Counter(e["from"] for e in edges)
    fan_in = Counter(e["to"] for e in edges)
    orphans = [n for n in nodes if fan_in.get(n, 0) == 0 and fan_out.get(n, 0) > 0]
    cycles = detect_cycles(edges)
    cuts = articulation(nodes, edges)

    os.makedirs(args.out, exist_ok=True)
    svg_text, hidden = svg(nodes, edges, cycles, fan_out, set(orphans), fan_in, cuts)
    open(os.path.join(args.out, "static.svg"), "w", encoding="utf-8").write(svg_text)
    open(os.path.join(args.out, "static.dot"), "w", encoding="utf-8").write(dot(nodes, edges))
    summary = {
        "nodes": len(nodes), "edges": len(edges), "hidden_back_edges": hidden,
        "cycles": len(cycles), "cycle_nodes": sorted({n for c in cycles for n in c})[:20],
        "orphans": sorted(orphans),
        "articulation": sorted(cuts),
        "fan_out_top": fan_out.most_common(10),
        "fan_in_top": fan_in.most_common(10),
    }
    json.dump(summary, open(os.path.join(args.out, "static_summary.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"静态图：{len(nodes)} 节点 / {len(edges)} 边 / {len(cycles)} 环 / {len(orphans)} 孤岛")
    print("扇出 top3：" + "，".join(f"{k} {v}" for k, v in fan_out.most_common(3)))
    print("扇入 top3：" + "，".join(f"{k} {v}" for k, v in fan_in.most_common(3)))
    if orphans:
        print("孤岛：" + "，".join(orphans[:5]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
