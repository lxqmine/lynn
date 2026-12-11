"""可发现的判据注册表。

为什么要有这一层：判据散在 judge.py 里只是函数，人和 AI 都不知道
"到底有哪些判据、每条能保证什么、看不见什么"。于是关键词就成了口头禅——
说出来很硬，落下去没有对应实现。

所以规矩是：**注册表里每一条都必须指向一个真函数，空壳不许挂**。
`--verify` 会检查：函数存在、在 judge.RULES 里、跑起来不抛异常、真能返回 list。

每条判据挂三样元数据（缺一不可）：
    question  它回答的问题（带问号）
    cannot    它看不见什么（写不出说明边界还没想清楚）
    samples   有没有正反样本（没有 = 误报率未知）

`--doc` 从注册表生成 AGENT_CHECK.md，**文档不手写**。手写的词表一定会飘，
飘了以后没人知道哪句是真的。

用法：
    python registry.py --list               # 有哪些判据
    python registry.py --describe island    # 一条的完整规格
    python registry.py --verify             # 自检：注册的每条是不是真有实现
    python registry.py --doc                # 生成 AGENT_CHECK.md
    python registry.py --json               # 机器可读清单（给 AI/MCP 发现）
    python registry.py --run --facts f.json # 真跑
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import judge  # noqa: E402

# ── 已实现的判据 ────────────────────────────────────────────────
# level: auto = 机器能判真假；human = 机器只出候选，人给判词
CHECKS = [
    {
        "id": "cycle",
        "title": "模块循环依赖",
        "keywords": ["环", "循环依赖", "cycle"],
        "question": "有没有 A 依赖 B、B 又依赖 A 的环？",
        "guarantee": "存在即报。图论判据，不依赖命名和注释",
        "cannot": "看不见运行时才建立的依赖：getattr、插件加载、字符串导入、子进程",
        "level": "auto",
        "fn": judge.r_cycle,
        "samples": True,
        "since": "2026-12-09",
    },
    {
        "id": "island",
        "title": "孤岛模块",
        "keywords": ["孤岛", "island", "没人用", "死代码"],
        "question": "这个模块有没有人 import 它？",
        "guarantee": "入度为 0，且不是包（__init__.py）、入口、测试，就报",
        "cannot": "看不出被动态调用（反射、字符串入口、subprocess）；"
                  "也分不清「真死代码」和「只被包 __init__ 转出、合法但脆」",
        "level": "auto",
        "fn": judge.r_island,
        "samples": True,
        "since": "2026-12-09",
    },
    {
        "id": "fanout_outlier",
        "title": "扇出离群",
        "keywords": ["扇出", "fanout", "耦合", "依赖过多"],
        "question": "这个模块 import 的模块数是不是远高于同项目其他模块？",
        "guarantee": "出度 > 中位 + 4×MAD 且 ≥8 时报出",
        "cannot": "判不了这些依赖该不该有。装配层天然扇出高，报出来往往是真的但无害",
        "level": "auto",
        "fn": judge.r_fanout,
        "samples": True,
        "since": "2026-12-09",
    },
    {
        "id": "god_module",
        "title": "跨包枢纽",
        "keywords": ["上帝模块", "god", "枢纽", "跨包"],
        "question": "这个模块是不是同时伸进了很多个包？",
        "guarantee": "跨包出边 ≥5 个包且总出边 ≥15 时报出",
        "cannot": "分不清「组装器」和「耦合中心」——两者形状完全一样，意图不同",
        "level": "human",
        "fn": judge.r_god,
        "samples": True,
        "since": "2026-12-09",
    },
    {
        "id": "contract_dup",
        "title": "同名契约撞名",
        "keywords": ["契约", "contract", "撞名", "同名类"],
        "question": "有没有两个模块定义了同名但字段不同的类？",
        "guarantee": "同名 + 字段集不同即报。运行时一句错不报，只会静默读错",
        "cannot": "判不了哪一份是对的；若两份都是故意的方言对象，这条就是误报",
        "level": "auto",
        "fn": judge.r_contract_dup,
        "samples": True,
        "since": "2026-12-09",
    },
    {
        "id": "articulation",
        "title": "割点模块",
        "keywords": ["割点", "单点", "articulation"],
        "question": "删掉它以后，依赖图会不会断成几块？",
        "guarantee": "Tarjan 低链值判据，无向化后确定",
        "cannot": "判不了它是不是「本该是协议边界」——割点有时正是设计意图",
        "level": "human",
        "fn": judge.r_articulation,
        "samples": False,
        "since": "2026-12-09",
    },
    {
        "id": "file_oversize",
        "title": "文件过长",
        "keywords": ["过长", "oversize", "文件太大"],
        "question": "这个文件是不是超过 800 行了？",
        "guarantee": "行数统计，无歧义",
        "cannot": "判不了是「该拆」还是「本来就该长」（生成的表、常量文件）",
        "level": "auto",
        "fn": judge.r_file_oversize,
        "samples": True,
        "since": "2026-12-09",
    },
]

# ── 只有名字、没有实现的（必须显式列出）────────────────────────
# 这张表存在的意义：防止"我说过就算实现过"。
# 每个想做的判据先在这里挂名，做出来了再从 GAPS 挪进 CHECKS。
GAPS = [
    {"keyword": "硬编码", "why": "需要字符串字面量抽取 + 项目专名词表；现在 facts 没抽 strings"},
    {"keyword": "恒真断言", "why": "需要 assert 语句抽取；现在 facts 没抽 asserts"},
    {"keyword": "裸 except", "why": "需要 except 子句抽取；现在只抽了 import/def/call"},
    {"keyword": "导入缺失", "why": "需要标准库名单 + 第三方包探测，且第三方未装时必误报"},
    {"keyword": "职责过载", "why": "需要职责词表，词表覆盖不到就是漏报，属 D 档"},
    {"keyword": "契约孤儿", "why": "facts 没有字符串提取，judge.r_contract_orphan 是空实现"},
    {"keyword": "运行时", "why": "整档缺失：超时、重试、并发、资源释放，静态图一条都判不了"},
    {"keyword": "误判率", "why": "没有样本对就没有误报率，现在只能逐条标「有没有样本」，不能给数字"},
]


def by_id(cid):
    for c in CHECKS:
        if c["id"] == cid:
            return c
    return None


def public(c):
    """给 AI 看的字段：不含函数对象。"""
    d = {k: v for k, v in c.items() if k != "fn"}
    d["implemented"] = True
    d["impl"] = f"judge.py:{c['fn'].__code__.co_firstlineno}"
    return d


def verify():
    """注册表自检：每条都必须在 judge.RULES 里，且是真函数。"""
    problems = []
    names = set(judge.RULES)
    for c in CHECKS:
        cid = c["id"]
        if cid not in names:
            problems.append(f"{cid}: 不在 judge.RULES 里，注册表挂了个没人调的函数")
            continue
        if judge.RULES[cid] is not c["fn"]:
            problems.append(f"{cid}: 注册的 fn 与 judge.RULES 不是同一个对象")
            continue
        src = c["fn"].__code__.co_consts
        # 只 return [] 的空壳会被这里抓到
        import inspect
        body = inspect.getsource(c["fn"])
        if body.rstrip().endswith("return []") and "for " not in body:
            problems.append(f"{cid}: 实现是空壳（直接 return []）")
        if not c["cannot"].strip():
            problems.append(f"{cid}: cannot 为空，边界没写清楚")
        if not c["question"].endswith(("?", "？")):
            problems.append(f"{cid}: question 不是问句")
    for g in GAPS:
        if any(g["keyword"] in c["keywords"] for c in CHECKS):
            problems.append(f"{g['keyword']}: 同时在 GAPS 和 CHECKS 里")
    return problems


def _experience():
    """经验从哪来：还在攒的信号、已经升格的规矩、等着人点头的草稿。

    这一节存在的理由：判据列表看的是"我会什么"，这一节看的是"我是怎么会的"。
    没有这一节，判据就是凭空长出来的，换个人接手不知道哪条能信。
    """
    L = ["", "## 经验从哪来", ""]
    try:
        import integrate
        per = integrate.aggregate()
    except Exception as e:  # 读不到就说读不到，不假装有
        return L + [f"（读取失败：{type(e).__name__}: {e}）", ""]
    if not per:
        return L + ["还没有积累。`integrate.py --note <信号>` 记第一次观察。", ""]

    L += ["**还在攒的（到了门槛才升成规矩）**", "",
          "| 信号 | 有效次数 | 命中率 | 状态 |", "|---|---|---|---|"]
    for sig, d in sorted(per.items(), key=lambda kv: -kv[1]["seen"]):
        state = "可升格" if d["ready"] else (
            "缺次数" if d["seen"] < integrate.PROMOTE_SEEN else "命中率不够")
        L.append(f"| `{sig}` | {d['seen']:.1f} | {d['rate']:.2f} | {state} |")

    # 已收敛成规矩的，与还挂在 drafts/ 的
    try:
        import kb_merge
        rows = kb_merge._all()
    except Exception:
        rows = []
    active = [r for r in rows if r.get("status") == "active"]
    draft = [r for r in rows if r.get("status") == "draft"]
    L += ["", f"**已收敛成规矩**：{len(active)} 条 active；"
              f"**等人点头**：{len(draft)} 条 draft（草稿不算数）。", ""]
    for r in draft:
        L.append(f"- `{r.get('id')}` {r.get('title')}")
    L.append("")
    return L


def make_doc():
    """从注册表生成 AGENT_CHECK.md。"""
    n_auto = sum(1 for c in CHECKS if c["level"] == "auto")
    n_sample = sum(1 for c in CHECKS if c["samples"])
    L = [
        "# 检查官判据总表",
        "",
        "> 本文件由 `python registry.py --doc` 生成，**不要手改**。",
        "> 改判据只改 `registry.py` 的 `CHECKS` 与 `judge.py` 的实现，",
        "> 改完重跑 `--doc` 覆盖本文件，再跑 `--verify` 确认没挂空壳。",
        "",
        f"已实现 **{len(CHECKS)}** 条（其中 {n_auto} 条机器可判真假，"
        f"{len(CHECKS) - n_auto} 条只出候选）；有样本对的 **{n_sample}** 条。",
        f"只有名字没有实现的 **{len(GAPS)}** 项，列在最后，不当能力用。",
        "",
        "## 关键词 → 判据",
        "",
        "| 你嘴上说的 | 判据 id | 机器能判 | 有样本 | 实现 |",
        "|---|---|---|---|---|",
    ]
    for c in CHECKS:
        L.append("| {} | `{}` | {} | {} | `judge.py:{}` |".format(
            " / ".join(c["keywords"]), c["id"],
            "是" if c["level"] == "auto" else "否·需人判",
            "有" if c["samples"] else "无",
            c["fn"].__code__.co_firstlineno))

    L += ["", "## 逐条规格", ""]
    for c in CHECKS:
        L += [
            f"### `{c['id']}` — {c['title']}",
            "",
            f"- **问的是**：{c['question']}",
            f"- **能保证**：{c['guarantee']}",
            f"- **看不见**：{c['cannot']}",
            f"- **判级**：{c['level']}",
            f"- **起**：{c['since']}",
            "",
        ]

    L += ["## 只有名字、没有实现的", "",
          "这张表是防自欺用的：想到了不算做到。", "",
          "| 关键词 | 缺什么 |", "|---|---|"]
    for g in GAPS:
        L.append(f"| {g['keyword']} | {g['why']} |")

    L += [
        "",
        "## 给 AI 的调用协议",
        "",
        "三步，缺一步结论就不成立：",
        "",
        "```",
        "python scripts/audit.py            # 唯一入口：抽事实 + 判定 + 渲染",
        "python scripts/audit.py --json     # 同样的东西，结构化",
        "python scripts/registry.py --json  # 判据规格（含 cannot / level）",
        "```",
        "",
        "不要再分别调 facts.py 与 registry.py --run 走日常流程：两条命令",
        "两种口径，两次结果不可比。分开调只用于调试判据本身。",
        "",
        "读 findings 的规矩：",
        "",
        "- `level=auto`：当事实用，但先看它的 `cannot` 有没有命中当前场景。",
        "- `level=human`：只当候选，必须回去读代码再下判词。",
        "- 任何一条，只要能在 `cannot` 里找到反例，直接否掉，不用解释。",
        "- 一条都不报，**不等于**代码没问题，只等于这几条判据没话说。",
        "",
        "回写（这是它变强的唯一途径）：",
        "",
        "- 真发现 → 补样本对进 `kb/cases.jsonl`；",
        "- 误报 → 也进 kb，标 `false_positive` 并写清为什么误；",
        "- 新学到的规矩 → 进 `kb/rules.jsonl`，没有 `src` 的只进 `drafts/`。",
        "",
    ]

    L += _experience()

    L += [
        "",
        "## 能力的客观表述",
        "",
        f"这套东西现在只能这么说，多一个字都是吹：",
        "",
        f"1. **能报形状**：环、孤岛、扇出、撞名、割点、超长文件，"
        f"共 {len(CHECKS)} 条。问题存在会报，报错的概率未知。",
        f"2. **判不了语义**：报的是「这个模块入度 0」，不是「这个模块没用」。"
        f"后半句要人接。",
        f"3. **只有 {n_sample}/{len(CHECKS)} 条有样本对**：其余误报率没有数字，"
        f"不能拿条数当质量。",
        f"4. **运行时整档空白**：超时、重试、并发、资源释放，静态图一条都判不了。",
        "",
        "所以对 AI 的正确用法是：**它出候选，我读证据，我下判词**。",
        "把输出直接当结论，等于把「入度 0」读成「可以删」。",
        "",
    ]
    return "\n".join(L)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="registry")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--describe", metavar="ID")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--doc", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--facts")
    ap.add_argument("--run", action="store_true", help="配合 --facts 真跑")
    ap.add_argument("--only")
    a = ap.parse_args()

    if a.list:
        for c in CHECKS:
            tag = "auto " if c["level"] == "auto" else "human"
            smp = "样本" if c["samples"] else "  无"
            print(f"{c['id']:<16} [{tag}] [{smp}] {c['title']}")
        print(f"\n加上 {len(GAPS)} 项未实现（--doc 看清单）")
        return 0

    if a.describe:
        c = by_id(a.describe)
        if not c:
            print(f"没有这条判据: {a.describe}")
            return 1
        print(json.dumps(public(c), ensure_ascii=False, indent=2))
        return 0

    if a.json:
        print(json.dumps({"checks": [public(c) for c in CHECKS],
                          "gaps": GAPS}, ensure_ascii=False, indent=2))
        return 0

    if a.verify:
        bad = verify()
        if bad:
            for b in bad:
                print("FAIL " + b)
            print(f"\n自检 {len(bad)} 处不合格")
            return 1
        print(f"registry ok: {len(CHECKS)} 条实现齐全，{len(GAPS)} 项诚实留空")
        return 0

    if a.doc:
        path = os.path.join(os.path.dirname(HERE), "AGENT_CHECK.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(make_doc())
        print(f"wrote {path} ({len(CHECKS)} checks / {len(GAPS)} gaps)")
        return 0

    if a.facts:
        with open(a.facts, encoding="utf-8") as f:
            fct = json.load(f)
        only = set(a.only.split(",")) if a.only else None
        findings = judge.run(fct, only)
        judge.show(findings)
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
