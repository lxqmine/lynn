"""本体落地：概念 → 观察面 → 关系。

docs/ONTOLOGY.md 是散文版；这个文件是它可执行的部分。

设计要点（来自主人的两句话）：

1. "这些词是先行的" —— 概念先于判据。判据是"概念 × 阈值 × 排除项"，
   所以判据可以有一百条，概念只有二十几个。
2. "网络本身也蕴含着这些定义" —— 边不是画的，是每个概念内部的
   `observable`（指向哪些事实原语）重叠出来的。加概念不用改图。

三个字段缺一不可：
    observable  指向哪些事实原语；写不出来的就是缺口，标 missing=True
    fail_when   什么条件下这个概念不再成立（必须写，否则本体硬化）
    coord       粒度 / 时态 / 确定性 三维坐标；不写坐标的概念不算定义

CLI:
    python concepts.py --list        # 全部概念
    python concepts.py --edges       # 由共享观察面算出来的关系
    python concepts.py --check       # 校验：实现是否存在、缺口是否真的缺、坐标是否齐
    python concepts.py --json
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# ---------------- 概念表 ----------------
# kind: existence / shape / pathology / temporal
# coord: (粒度, 时态, 确定性)
#   granularity: file / module / pkg / project
#   temporal   : static / startup / runtime / replay
#   certainty  : certain / likely / hint

CONCEPTS = [
    # --- 存在 ---
    dict(id="E1", name="module", cn="模块", kind="existence",
         claim="一个能被 import 的编译单元",
         observable={"module.id", "module.path", "module.lines"},
         fail_when="单文件脚本项目：模块=文件，这一层没有信息量",
         coord=("module", "static", "certain"), impl=None),
    dict(id="E2", name="dependency", cn="依赖", kind="existence",
         claim="A 要 B 存在才能正确工作",
         observable={"edge.from", "edge.to", "edge.kind"},
         fail_when="kind=dynamic（subprocess/getattr）时静态图看不见，只覆盖一半",
         coord=("module", "static", "likely"), impl=None),
    dict(id="E3", name="contract", cn="契约", kind="existence",
         claim="两侧共同承诺的形状：名字、字段、顺序、错误语义",
         observable={"defs.name", "defs.fields", "defs.args"},
         fail_when="纯位置参数、无类型标注时只剩参数个数，不足以判",
         coord=("module", "static", "certain"), impl="contract_dup"),
    dict(id="E4", name="state", cn="状态", kind="existence",
         claim="跨调用存活的值",
         observable={"assigns.name", "defs.fields"},
         fail_when="函数内闭包、缓存、外部存储里的状态看不见",
         coord=("module", "static", "likely"), impl=None, missing=True),
    dict(id="E5", name="boundary", cn="边界", kind="existence",
         claim="谁能直接改状态，谁只能发请求",
         observable={"assigns.name", "calls.name", "defs.fields"},
         fail_when="需要写入点与调用图，当前 facts 不抽写入点",
         coord=("module", "static", "hint"), impl=None, missing=True),
    dict(id="E6", name="entry", cn="入口", kind="existence",
         claim="外部能触达的第一跳",
         observable={"module.has_main_guard", "module.path", "module.id"},
         fail_when="库项目没有入口，此时只有测试和包导出算入口",
         coord=("module", "static", "certain"), impl=None),

    # --- 形状 ---
    dict(id="S1", name="degree", cn="度", kind="shape",
         claim="一个模块上连了几条边",
         observable={"edge.from", "edge.to"},
         fail_when="存在 dynamic 边（subprocess/getattr）时，度只是下界",
         coord=("module", "static", "certain"), impl=None),
    dict(id="S2", name="fan-in", cn="扇入", kind="shape",
         claim="多少模块依赖它",
         observable={"edge.from", "edge.to"},
         fail_when="存在 dynamic 边时扇入会低估，看不见的调用方不计入",
         coord=("module", "static", "certain"), impl=None),
    dict(id="S3", name="fan-out", cn="扇出", kind="shape",
         claim="它依赖多少模块",
         observable={"edge.from", "edge.to"},
         fail_when="存在 dynamic 边时扇出会低估",
         coord=("module", "static", "certain"), impl="fanout_outlier"),
    dict(id="S4", name="depth", cn="深度", kind="shape",
         claim="到叶子最长路径",
         observable={"edge.from", "edge.to"},
         fail_when="有环时未定义，必须先判环",
         coord=("project", "static", "certain"), impl=None),
    dict(id="S5", name="cycle", cn="环", kind="shape",
         claim="依赖图里的回路",
         observable={"edge.from", "edge.to"},
         fail_when="允许循环的项目里，环是设计不是病",
         coord=("project", "static", "certain"), impl="cycle"),
    dict(id="S6", name="articulation", cn="割点", kind="shape",
         claim="拿掉它图就断成两半",
         observable={"edge.from", "edge.to"},
         fail_when="图本身不连通时割点失去意义",
         coord=("project", "static", "certain"), impl="articulation"),
    dict(id="S7", name="cohesion", cn="内聚", kind="shape",
         claim="同模块内元素服务同一目的的程度",
         observable={"defs.name", "module.duty_tags"},
         fail_when="代理指标：真内聚要看语义，标签只是近似；当前无实现",
         coord=("module", "static", "hint"), impl=None, missing=True),
    dict(id="S9", name="scale", cn="规模", kind="shape",
         claim="一个模块的体量（行数）",
         observable={"module.lines", "module.path"},
         fail_when="大不等于差：数据表、自动生成代码天然长",
         coord=("module", "static", "certain"), impl="file_oversize"),
    dict(id="S8", name="coupling", cn="耦合", kind="shape",
         claim="两模块之间的信息交换量",
         observable={"edge.from", "edge.to", "module.id"},
         fail_when="只数边不数数据量，类型层面看不见",
         coord=("module", "static", "likely"), impl=None),

    # --- 病理 ---
    dict(id="P1", name="island", cn="孤岛", kind="pathology",
         claim="扇入为零且不是入口、包、测试",
         observable={"edge.from", "edge.to", "module.path", "module.has_main_guard"},
         fail_when="项目无集中入口时，排除项会放过真孤岛",
         coord=("module", "static", "certain"), impl="island"),
    dict(id="P2", name="god", cn="上帝模块", kind="pathology",
         claim="扇出与跨包数同时越界",
         observable={"edge.from", "edge.to", "module.id"},
         fail_when="阈值随项目规模变，小项目够不着",
         coord=("module", "static", "likely"), impl="god_module"),
    dict(id="P3", name="contract_dup", cn="重复契约", kind="pathology",
         claim="同名不同形的两份定义",
         observable={"defs.name", "defs.fields"},
         fail_when="同名但确实是不同方言对象时，这是人的判断",
         coord=("module", "static", "certain"), impl="contract_dup"),
    dict(id="P4", name="implicit", cn="隐式边", kind="pathology",
         claim="运行时才建立、静态看不见的依赖",
         observable={"imports.kind", "imports.target"},
         fail_when="靠同名注释声明豁免时，注释本身不可信——它也是文本",
         coord=("module", "static", "hint"), impl=None),
    dict(id="P5", name="hardcode", cn="硬编码", kind="pathology",
         claim="与环境相关的值写进源码",
         observable={"strings.text", "strings.lineno"},
         fail_when="测试夹具、文档示例里出现是正常的",
         coord=("module", "static", "likely"), impl=None),
    dict(id="P6", name="half-baked", cn="半成品", kind="pathology",
         claim="字段写了，全项目没有读取点",
         observable={"assigns.name", "calls.name"},
         fail_when="只为序列化存在的字段是合法的",
         coord=("module", "static", "likely"), impl=None),

    # --- 时序 ---
    dict(id="T1", name="lifecycle", cn="生命周期", kind="temporal",
         claim="从创建到销毁的必经阶段，每段有进入/退出条件",
         observable={"module.duty_tags", "calls.name"},
         fail_when="没有状态机声明时只能靠约定名字猜",
         coord=("module", "runtime", "hint"), impl=None),
    dict(id="T2", name="idempotence", cn="幂等", kind="temporal",
         claim="同一操作做两次等于做一次",
         observable={"assigns.name", "calls.name"},
         fail_when="需要写入点与去重键，当前不抽",
         coord=("module", "replay", "hint"), impl=None),
    dict(id="T3", name="timeout", cn="超时", kind="temporal",
         claim="有界等待",
         observable={"calls.name", "strings.text"},
         fail_when="有参数但从不触发，等于没有",
         coord=("module", "runtime", "likely"), impl=None),
    dict(id="T4", name="checkpoint", cn="断点", kind="temporal",
         claim="中断后能恢复的位置",
         observable={"calls.name", "strings.text"},
         fail_when="存了但恢复路径没测过，等于没有",
         coord=("module", "runtime", "likely"), impl=None),
    dict(id="T5", name="gate", cn="闸门", kind="temporal",
         claim="放行/拦截的判定点",
         observable={"calls.name", "strings.text"},
         fail_when="fail-open（默认放行）时闸门形同虚设",
         coord=("module", "runtime", "likely"), impl=None),
    dict(id="T6", name="silent-death", cn="静默失效", kind="temporal",
         claim="出错但形状正常：没报错、没日志、结果看起来合理",
         observable={"calls.name", "strings.text"},
         fail_when="需要运行时对照，静态看不到",
         coord=("project", "runtime", "hint"), impl=None, missing=True),
]

BY_ID = {c["id"]: c for c in CONCEPTS}

# 关系类型由"两个概念各自怎么用共享原语"决定，不由作者声明
REL_KIND = {
    ("shape", "pathology"): "特化",
    ("existence", "pathology"): "特化",
    ("pathology", "pathology"): "同族",
    ("temporal", "temporal"): "同族",
    ("existence", "shape"): "被测量",
}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def edges(min_w=0.5, cross_only=True):
    out = []
    for i, a in enumerate(CONCEPTS):
        for b in CONCEPTS[i + 1:]:
            w = jaccard(a["observable"], b["observable"])
            if w < min_w:
                continue
            cross = a["kind"] != b["kind"]
            if cross_only and not cross:
                continue
            kind = REL_KIND.get((a["kind"], b["kind"])) or REL_KIND.get(
                (b["kind"], a["kind"])) or "共享面"
            out.append(dict(a=a["id"], b=b["id"], w=round(w, 2), kind=kind,
                            shared=sorted(a["observable"] & b["observable"])))
    return sorted(out, key=lambda x: -x["w"])


def family_groups():
    """同层内部因为共用同一观察面而为 1.0 的，不逐条列，按族归并。"""
    g = {}
    for c in CONCEPTS:
        g.setdefault(c["kind"], []).append(c["id"])
    return g


def check():
    """本体自身的四条体检。"""
    problems = []
    try:
        import judge as J
    except Exception as e:  # noqa: BLE001
        J = None
        problems.append(("import", f"judge 引入失败：{e}"))

    for c in CONCEPTS:
        # 1 坐标必须齐
        g, t, d = c["coord"]
        if g not in ("file", "module", "pkg", "project"):
            problems.append((c["id"], f"粒度非法：{g}"))
        if t not in ("static", "startup", "runtime", "replay"):
            problems.append((c["id"], f"时态非法：{t}"))
        if d not in ("certain", "likely", "hint"):
            problems.append((c["id"], f"确定性非法：{d}"))
        # 2 失效条件必须写（缺口可以写"全部失效"，但不能空）
        if not c["fail_when"]:
            problems.append((c["id"], "缺 fail_when：这条概念会硬化"))
        # 3 有实现的，judge 里必须真有这条规则
        if c["impl"] and J is not None:
            if c["impl"] not in J.RULES:
                problems.append((c["id"], f"impl={c['impl']} 不在 judge.RULES"))
        # 4 标了 missing 的，不许同时有实现（自欺）
        if c.get("missing") and c["impl"]:
            problems.append((c["id"], "标了缺口却挂了实现"))

    # 5 judge 里有、本体里没有的规则，是"没归位的判据"
    if J is not None:
        covered = {c["impl"] for c in CONCEPTS if c["impl"]}
        for r in J.RULES:
            if r not in covered:
                problems.append(("judge", f"规则 {r} 没有对应概念"))
    return problems


def show_list():
    print(f"{'id':4} {'kind':10} {'name':18} {'impl':14} 坐标")
    for c in CONCEPTS:
        g, t, d = c["coord"]
        impl = c["impl"] or ("缺口" if c.get("missing") else "—")
        print(f"{c['id']:4} {c['kind']:10} {c['name']:18} {impl:14} {g}/{t}/{d}")


def show_edges(min_w=0.5):
    fam = family_groups()
    print("同族（共用同一观察面，不逐条列）：")
    for k, ids in fam.items():
        print(f"  {k:10} {len(ids):2} 条  {' '.join(ids)}")
    print("\n跨族（由观察面重叠算出，不是画的）：")
    es = edges(min_w=min_w)
    if not es:
        print("  （无）")
    for e in es:
        a, b = BY_ID[e["a"]], BY_ID[e["b"]]
        print(f"  {e['w']:.2f}  {a['name']:14} — {b['name']:14} [{e['kind']}]  共享: {', '.join(e['shared'])}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--edges", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-w", type=float, default=0.5)
    a = ap.parse_args()

    if a.json:
        print(json.dumps(dict(concepts=CONCEPTS, edges=edges(a.min_w),
                              problems=check()), ensure_ascii=False, indent=1))
        return 0
    if a.check:
        ps = check()
        if not ps:
            print("concepts ok: 坐标齐全、失效条件齐全、实现与 judge 对得上")
            return 0
        for cid, msg in ps:
            print(f"  FAIL {cid}: {msg}")
        return 1
    if a.edges:
        show_edges(a.min_w)
        return 0
    show_list()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
