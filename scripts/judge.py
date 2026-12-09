#!/usr/bin/env python3
"""judge — 把 facts 判成 findings。不产出分数，只产出可反驳的断言。

每条 finding 的结构刻意做成"能被一个人一句话否掉"的样子：
  {rule, subject, evidence[], because, severity, needs_human}

为什么不做分数：分数会变成目标，目标一变最优策略就是改判据。
findings 不能——要么那条断言成立，要么不成立。

四档判据（越往下越需要人）:
  A 图论     : 环、孤岛、扇出离群、割点。纯算法，误报只来自"边定义"
  B 结构镜像 : 同名契约字段不一致、字符串键无对应字段。能自动，但方向不明
  C 启发式   : 上帝模块、层级倒挂。给候选，阈值是品味
  D 语义     : 这里不判。只记录人说了什么

用法:
  python judge.py --facts _facts.json
  python judge.py --facts _facts.json --jsonl findings.jsonl
  python judge.py --facts _facts.json --only cycle,island
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ENTRY_HINT = ("__init__", "__main__", "main", "conftest", "setup", "cli", "run_selftest")


def _fid(rule, subject):
    return f"{rule}:{subject}"


def _mk(rule, subject, evidence, because, severity, needs_human=False):
    return {"rule": rule, "subject": subject, "evidence": evidence,
            "because": because, "severity": severity, "needs_human": needs_human}


def _is_entry(mod, m):
    last = mod.split(".")[-1]
    return (last in ENTRY_HINT or "test" in last.lower()
            or m.get("has_main_guard", False))


def _is_pkg(m):
    return m.get("path", "").endswith("__init__.py")


def _is_test(mod, m):
    return "test" in mod.lower() or "test" in m.get("path", "").lower()


def _graph(f):
    out, inn = {}, {}
    for e in f["edges"]:
        out.setdefault(e["from"], []).append(e["to"])
        inn.setdefault(e["to"], []).append(e["from"])
    return out, inn


def r_cycle(f, out):
    """有向图找环。三色 DFS + 栈回溯，环里的模块全点名。"""
    color, stack, found = {}, [], []
    seen_cycles = set()

    def dfs(u):
        color[u] = 1
        stack.append(u)
        for v in out.get(u, []):
            if color.get(v, 0) == 0:
                dfs(v)
            elif color.get(v) == 1:
                i = stack.index(v)
                cyc = tuple(stack[i:])
                key = tuple(sorted(cyc))
                if key not in seen_cycles:
                    seen_cycles.add(key)
                    found.append(list(cyc) + [v])
        stack.pop()
        color[u] = 2

    for m in f["modules"]:
        if color.get(m, 0) == 0:
            dfs(m)
    return [_mk("cycle", " -> ".join(c), [{"path": c}],
                "依赖成环：改其中任一层都会连带另一层，无法独立演进", "high")
            for c in found]


def r_island(f, out, inn):
    """入边为 0。三类必须先排除，否则这份报告会淹没在噪声里：

    - 包（__init__.py）：它是导出表，没人 import 它是正常的；
    - 入口（__main__、cli、有 if __name__ 的）：它被系统外的命令行调用；
    - 测试：它被 pytest 调用。
    """
    res = []
    for m, meta in f["modules"].items():
        if inn.get(m) or _is_entry(m, meta) or _is_pkg(meta):
            continue
        # 只被包 __init__ 再导出的：合法但脆（改名只有运行时报错），单列低一级
        via_init = [x for x in inn.get(m, [])]
        res.append(_mk("island", m,
                       [{"path": meta["path"], "lines": meta["lines"],
                         "defs": [d["name"] for d in meta["defs"]][:6]}],
                       "没有任何模块 import 它，也不像入口。要么删，要么它本该被接上",
                       "medium"))
    return res


def r_fanout(f, out):
    """出边离群。用中位数与中位绝对偏差，不用均值——单个巨物会把均值拉走。

    出度必须按 f["modules"] 的全集算：只遍历 out 里出现过的键，
    出度为 0 的模块就进不了分母，剩下那个唯一的 hub 会把自己算成"中位"，
    然后永远不越界——一个只有单个扇出中心的图必然漏报。
    """
    deg = {m: (len(out[m]) if m in out else 0) for m in f["modules"]}
    if not deg:
        return []
    vals = sorted(deg.values())
    med = vals[len(vals) // 2]
    dev = sorted(abs(d - med) for d in deg.values())
    mad = dev[len(dev) // 2] or 1
    res = []
    for m, d in deg.items():
        if _is_test(m, f["modules"].get(m, {})):
            continue
        if d >= med + 4 * mad and d >= 8:
            res.append(_mk("fanout_outlier", m,
                           [{"out_degree": d, "median": med, "mad": mad,
                             "targets": sorted(set(out.get(m, [])))[:10]}],
                           "出边远高于中位：它同时知道太多东西，任何改动都会波及它",
                           "medium"))
    return res


def r_contract_dup(f):
    """同名类在不同模块各定义一份，字段集不同。

    这是能自动判的契约问题里最硬的一种：同一个名字、两份定义、
    字段对不上——调用方按下标或用 kwargs 时不会报错，只会静默错。
    但它判不了"哪一份是对的"，所以只报冲突不报结论。
    """
    by_name = {}
    for m, meta in f["modules"].items():
        for d in meta["defs"]:
            if d["kind"] == "class":
                by_name.setdefault(d["name"], []).append((m, d))
    res = []
    for name, defs in by_name.items():
        if len(defs) < 2:
            continue
        fs = [tuple(sorted(d["fields"])) for _, d in defs]
        if len(set(fs)) > 1:
            res.append(_mk("contract_dup", name,
                           [{"module": m, "lineno": d["lineno"], "fields": d["fields"]}
                            for m, d in defs],
                           "同名类有两份字段不同的定义；调用处不会报错，只会静默读错",
                           "high"))
    return res


def r_contract_orphan(f):
    """（未实现）dataclass 字段名被当字符串键用，但类定义里没有这个字段。

    留这个空函数是为了让"注册表里有的东西必须真有实现"这条规矩可见：
    它的形态是 rule，但 facts 里还没有字符串抽取，所以它判不出来。
    这种条目一律标 implemented=False，不许出现在主表里冒充能力。
    """
    return []


def r_articulation(f, out, inn):
    """割点：删掉它以后，依赖图会不会断成几块。

    用 Tarjan 低链值判。无向化后看 dfn/low 关系，命中即报。
    局限：割点有时正是设计意图（协议边界、唯一出口），所以只给候选。
    """
    sys.setrecursionlimit(10000)
    adj = {}
    for m in f["modules"]:
        adj.setdefault(m, set())
    for e in f["edges"]:
        adj.setdefault(e["from"], set()).add(e["to"])
        adj.setdefault(e["to"], set()).add(e["from"])

    dfn, low, res = {}, {}, []
    timer = [0]

    def dfs(u, parent):
        timer[0] += 1
        dfn[u] = low[u] = timer[0]
        children = 0
        cut = False
        for v in adj.get(u, ()):
            if v not in dfn:
                children += 1
                dfs(v, u)
                low[u] = min(low[u], low[v])
                if parent is not None and low[v] >= dfn[u]:
                    cut = True
            elif v != parent:
                low[u] = min(low[u], dfn[v])
        if parent is None and children > 1:
            cut = True
        if cut:
            meta = f["modules"].get(u, {})
            # 入口与测试天然是割点：它们是叶子，删掉当然断。这类不算单点风险
            if _is_entry(u, meta) or _is_test(u, meta) or _is_pkg(meta):
                return
            res.append(_mk("articulation", u,
                           [{"path": meta.get("path", ""),
                             "lines": meta.get("lines", 0),
                             "degree": len(adj.get(u, ()))}],
                           "删掉它图会断成几块；可能是设计意图，也可能是单点",
                           "medium", needs_human=True))

    for m in list(adj):
        if m not in dfn:
            dfs(m, None)
    return res


def r_file_oversize(f):
    """文件过长。行数是唯一事实，判不了"该不该拆"。"""
    res = []
    for m, meta in f["modules"].items():
        n = meta.get("lines", 0)
        if n > MAX_FILE_LINES:
            res.append(_mk("file_oversize", m,
                           [{"path": meta["path"], "lines": n,
                             "limit": MAX_FILE_LINES}],
                           f"{n} 行 > {MAX_FILE_LINES} 行；该拆还是该长，得看它是不是常量表",
                           "low"))
    return res


def r_god(f, out):
    """跨包出边过多：一个模块同时改 5 个以上业务包，名义是入口实际是组装器。"""
    res = []
    for m, outs in out.items():
        if _is_test(m, f["modules"].get(m, {})):
            continue
        pkgs = {t.split(".")[1] if t.count(".") >= 1 else t for t in outs}
        own = m.split(".")[1] if m.count(".") >= 1 else m
        foreign = {p for p in pkgs if p != own}
        if len(foreign) >= 5 and len(outs) >= 15:
            res.append(_mk("god_module", m,
                           [{"out_degree": len(outs), "foreign_pkgs": sorted(foreign)}],
                           "跨包出边过多：所有层都靠它拼，改任何一层都得动它",
                           "medium", needs_human=True))
    return res


MAX_FILE_LINES = 800

RULES = {"cycle": r_cycle, "island": r_island, "fanout_outlier": r_fanout,
         "contract_dup": r_contract_dup, "god_module": r_god,
         "articulation": r_articulation, "file_oversize": r_file_oversize}

# 需要 out/inn 两个图的签名表；其余只吃 f
_GRAPH_ARITY = {"cycle": 1, "fanout_outlier": 1, "god_module": 1,
                "island": 2, "articulation": 2,
                "contract_dup": 0, "file_oversize": 0}


def run(f, only=None):
    out, inn = _graph(f)
    res = []
    for name, fn in RULES.items():
        if only and name not in only:
            continue
        arity = _GRAPH_ARITY.get(name, 0)
        if arity == 2:
            res += fn(f, out, inn)
        elif arity == 1:
            res += fn(f, out)
        else:
            res += fn(f)
    return res


def show(findings):
    if not findings:
        print("findings: 0（这只说明这几条判据没话说，不说明代码没问题）")
        return
    print(f"findings: {len(findings)}")
    for x in findings:
        tag = "需人判" if x["needs_human"] else "可自动"
        print(f"  [{x['severity']}/{tag}] {x['rule']}  {x['subject']}")
        print(f"      {x['because']}")
        for e in x["evidence"][:3]:
            print(f"      · {json.dumps(e, ensure_ascii=False)[:160]}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="judge")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--jsonl", metavar="FILE")
    ap.add_argument("--only", metavar="LIST")
    a = ap.parse_args()
    with open(a.facts, encoding="utf-8") as fp:
        f = json.load(fp)
    only = set(x.strip() for x in a.only.split(",")) if a.only else None
    res = run(f, only)
    show(res)
    if a.jsonl:
        with open(a.jsonl, "w", encoding="utf-8") as fp:
            for x in res:
                fp.write(json.dumps(x, ensure_ascii=False) + "\n")
        print(f"wrote {a.jsonl}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
