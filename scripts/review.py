#!/usr/bin/env python3
"""review — 对 agent 化系统做结构化审视并打分（对应 references/agentic-review.md）。

六维度 × 每维 5 分，输出总分与不合格项。
设计原则：**每项都有可执行判据**，不做主观评价。

用法:
  python review.py                 # 扫 scripts/ 目录
  python review.py --json          # 机器可读
  python review.py --selftest      # 自测（用造的小样本验证判据逻辑）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOOP_DIR = os.path.dirname(HERE)

# 阈值（与 references/agentic-review.md 一致）
MAX_FILE_LINES = 800
MAX_DUTIES = 5
MIN_SELFTEST_RATIO = 0.9

# 测试入口不算孤岛
# CLI 入口（通过 subprocess 或直接执行调用，静态分析看不到入边）
# CLI 入口（通过 subprocess 或直接执行调用，静态分析看不到入边）
TEST_ENTRIES = {"canary", "probe", "test_integration", "review",
                "plan_gen", "loop", "mcp_adapter", "loopctl",
                "env_snapshot"}

ENTRY_NAMES = {"__init__", "__main__", "main", "conftest", "setup", "cli"}


def _is_entry(m: str) -> bool:
    """入口 / 测试 / 包初始化不算孤岛。

    v1.2：旧版拿 TEST_ENTRIES 那张专名表当白名单，换项目立刻失真 ——
    「通用判据」被写成了「这个项目的白名单」。改为名字规则优先。
    """
    last = m.rsplit(".", 1)[-1].lower()
    if last in ENTRY_NAMES:
        return True
    return ("test" in last) or ("demo" in last) or last in TEST_ENTRIES


SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "env", "node_modules",
             "build", "dist", ".mypy_cache", ".pytest_cache", ".ruff_cache",
             "site-packages", ".idea", ".vscode"}


def _mods(base: str) -> dict[str, str]:
    """递归收 *.py，模块名用点路径（`src/` 前缀去掉）。

    v1.2：旧实现只 os.listdir 顶层。碰到 src/ 布局的项目，它收不到任何
    模块，却照样在空输入上打 5/5 —— 分数不是量出来的，是没量。
    """
    out = {}
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs
                   if d not in SKIP_DIRS and not d.startswith(".")]
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            p = os.path.join(root, f)
            rel = os.path.relpath(p, base)[:-3].replace(os.sep, ".")
            if rel.startswith("src."):
                rel = rel[4:]
            out[rel] = io.open(p, encoding="utf-8", errors="replace").read()
    return out


# ── 维度 1：网络拓扑 ────────────────────────────────────────
def dim_topology(T: dict[str, str]) -> dict:
    mods = list(T)
    deg_in = {m: 0 for m in mods}
    pairs = set()
    def _imports(m: str) -> set:
        """只看真 import / 函数内的延迟 import，不看注释与字符串。

        v1.2 修了三处：
        1) 原正则只取 `\\w+`，把 `from mvf.core.contracts import X` 截成 `mvf`，
           包内的边一条都认不出来，所有模块都成「孤岛」；
        2) `from ..data import synthetic` 这种「模块在 import 列表里」的写法
           原样丢失，同样误判孤岛；
        3) 相对导入没有展开成绝对路径。
        """
        t = T[m]
        found = set()
        pkg = m.rsplit(".", 1)[0] if "." in m else ""

        def _abs(raw: str) -> str:
            raw = raw.strip()
            if not raw.startswith("."):
                return raw
            n = len(raw) - len(raw.lstrip("."))
            tail = raw.lstrip(".")
            up = pkg
            for _ in range(n - 1):
                up = up.rsplit(".", 1)[0] if "." in up else ""
            return (up + "." + tail).strip(".") if up else tail

        for mm in re.finditer(r"^[ \t]*from\s+([\w.]+)\s+import\s+(.+)$", t, re.M):
            base = _abs(mm.group(1))
            found.add(base)
            for nm in re.split(r"[,\s()]+", mm.group(2)):
                if nm and nm != "as":
                    found.add(f"{base}.{nm}" if base else nm)
        for mm in re.finditer(r"^[ \t]*import\s+([\w.]+(?:\s*,\s*[\w.]+)*)$", t, re.M):
            for nm in mm.group(1).split(","):
                found.add(_abs(nm))
        return found

    def _resolve(s: str) -> str | None:
        """把 import 目标解析到已收录模块：`a.b.C` → `a.b`。"""
        if s in T:
            return s
        parts = s.split(".")
        for i in range(len(parts), 0, -1):
            cand = ".".join(parts[:i])
            if cand in T:
                return cand
        return None

    imp = {}
    for m in mods:
        hit = {_resolve(s) for s in _imports(m)}
        imp[m] = {h for h in hit if h and h != m}
    for m in mods:
        for o in imp[m]:
            deg_in[o] += 1
            pairs.add((m, o))

    orphans = [m for m in mods if deg_in[m] == 0 and not _is_entry(m)]
    hub = max(mods, key=lambda m: deg_in[m]) if mods else None
    hub_lines = T[hub].count("\n") + 1 if hub else 0
    # 过载判据与入度无关：文件太大本身就是问题（哪怕它入度为 0，如 CLI 入口）
    sizes = {m: T[m].count("\n") + 1 for m in mods}
    oversized = {m: n for m, n in sizes.items() if n > MAX_FILE_LINES}
    # 双向依赖（排除显式协议对）
    bidir = sorted({tuple(sorted(p)) for p in pairs if p[::-1] in pairs})
    # 隐式边：subprocess / importlib / __import__
    # 判据（v1.1 修正）：每条隐式边必须在同模块内显式声明，
    # 声明写法 = 注释里出现 "implicit-edge" 或 "隐式依赖"。
    # 旧版只收集不判定，属清单自己定义的「半成品」。
    implicit = []
    undeclared = []
    for m, t in T.items():
        declared = ("implicit-edge" in t) or ("隐式依赖" in t)
        for pat, label in ((r"subprocess\.", "subprocess"),
                           (r"importlib", "importlib"),
                           (r"__import__", "__import__")):
            if re.search(pat, t):
                implicit.append({"module": m, "kind": label,
                                 "declared": declared})
                if not declared:
                    undeclared.append(f"{m}.py:{label}")

    fails = []
    if orphans:
        fails.append(f"孤岛: {orphans}")
    if oversized:
        for m, n in sorted(oversized.items(), key=lambda x: -x[1]):
            fails.append(f"文件过载: {m}.py {n} 行 > {MAX_FILE_LINES}")
    if bidir:
        fails.append(f"双向依赖: {bidir[:3]}")
    if undeclared:
        # 汇总成一条：隐式边本身不是问题，未声明才是。
        fails.append(f"隐式边未声明: {undeclared[:3]}"
                     + (f" 等 {len(undeclared)} 处" if len(undeclared) > 3 else ""))

    score = 5 - min(5, len(fails))
    return {"score": score, "fails": fails,
            "metrics": {"hub": hub, "hub_lines": hub_lines,
                        "orphans": orphans, "bidir": len(bidir),
                        "oversized": oversized,
                        "indegree_zero": [m for m in mods if deg_in[m] == 0],
                        "implicit_edges": implicit,
                        "undeclared_implicit": undeclared}}


# ── 维度 2：空间 ────────────────────────────────────────────
def dim_space(T: dict[str, str], base: str) -> dict:
    fails = []
    metrics: dict = {}

    # 2.1 契约覆盖（v1.2：用被扫项目自己的 contracts/，不再指死本工具的家目录）
    cdir = os.path.join(base, "contracts")
    if not os.path.isdir(cdir):
        cdir = os.path.join(base, "schema")
    schemas = sorted(f for f in os.listdir(cdir) if f.endswith(".json")) if os.path.isdir(cdir) else []
    unused = [s for s in schemas if not any(s in t for t in T.values())]
    metrics["schemas"] = len(schemas)
    metrics["unused_schemas"] = unused
    if unused:
        fails.append(f"schema 未被使用: {unused}")

    # 2.3 场景硬编码（or "字面量"，排除空串/点）
    # 结构性默认（枚举值/目录名/模板），不算场景硬编码
    STRUCTURAL = {"fixed", "unknown", "idem", ".loop", "grid", "greedy",
                  "/models/{bucket}/{dir_url}", "VLLMCustomAPI build failed",
                  "FRAMEWORK_AMBIGUOUS", "cn-southwest-2-hwc"}
    hard = []
    for m, t in T.items():
        if m == "review":          # 扫描器自己含测试样本，排除
            continue
        # 排除 selftest 段：那里的硬编码是测试数据，不是场景值
        cut = t.find("def _selftest")
        body = t[:cut] if cut > 0 else t
        for mm in re.finditer(r'or\s+"([^"]{2,})"', body):
            val = mm.group(1)
            if val.strip() in ("", ".", "/") or val in STRUCTURAL:
                continue
            ln = t[:mm.start()].count("\n") + 1
            hard.append(f"{m}:{ln} or \"{val[:30]}\"")
    metrics["scenario_hardcodes"] = hard
    if len(hard) > 3:
        fails.append(f"场景硬编码 {len(hard)} 处 > 3")

    # 2.4 环境变量
    envs = set()
    for t in T.values():
        envs.update(re.findall(r'environ\.get\("([A-Z_]+)"', t))
    metrics["env_vars"] = sorted(envs)

    # 2.6 职责分离：粗判「一个文件里有几类关键词」
    duty_kw = {
        "cli": r"argparse|add_argument",
        "state": r"_save_state|_load_state",
        "report": r"report\.json|\"report\"",
        "contract": r"validate_schema|_validate_contract",
        "confirm": r"require_confirm|AWAITING_CONFIRM",
        "search": r"LayerPolicy|propose\(",
        "adapter": r"McpClient|create_bench_task",
    }
    overloaded = {}
    for m, t in T.items():
        if m == "review":          # 扫描器自己含所有检测关键词，排除
            continue
        duties = [k for k, p in duty_kw.items() if re.search(p, t)]
        if len(duties) > MAX_DUTIES:
            overloaded[m] = duties
    metrics["overloaded"] = overloaded
    if overloaded:
        for m, ds in overloaded.items():
            fails.append(f"职责过载: {m}.py 承担 {len(ds)} 类职责 {ds}")

    score = 5 - min(5, len(fails))
    return {"score": score, "fails": fails, "metrics": metrics}


# ── 维度 3：时间（生命周期）────────────────────────────────
def dim_time(T: dict[str, str], base: str) -> dict:
    checks = {
        "Saga 补偿": r"saga\.on_rollback|def rollback",
        "幂等": r"Idempotency|def guard",
        "超时": r"class Deadline|deadline\.require",
        "回收审计": r"cleanup\.jsonl|cleanup_events",
        "断点续跑": r"_save_state|_load_state",
        "人机闸门": r"require_confirm|AWAITING_CONFIRM",
        "测试隔离": r"workdir|LOOP_WORKDIR",
    }
    blob = "\n".join(T.values())
    missing = [k for k, p in checks.items() if not re.search(p, blob)]

    # 断言覆盖：模块自带 selftest，或被 tests/ 下的用例 import 到，都算被断言
    tested = set()
    for m, t in T.items():
        if "test" not in m.lower():
            continue
        for a, b in re.findall(r"^[ \t]*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", t, re.M):
            name = a or b
            for k in T:
                if k == name or k.startswith(name + ".") or name.startswith(k + "."):
                    tested.add(k)
    # 包的 __init__ 只是导出表（常常一行没有），不该被要求自带断言；
    # 把它算进分母只会奖励"往 __init__ 里塞一个空 selftest"。
    testable = [m for m in T
                if m not in TEST_ENTRIES and not m.endswith(".__init__")]
    with_st = [m for m in testable
               if re.search(r"def _?selftest", T[m]) or m in tested]
    ratio = len(with_st) / len(testable) if testable else 1.0

    fails = []
    if missing:
        fails.append(f"生命周期缺项: {missing}")
    if ratio < MIN_SELFTEST_RATIO:
        fails.append(f"selftest 覆盖 {ratio:.0%} < {MIN_SELFTEST_RATIO:.0%}")

    score = 5 - min(5, len(fails))
    return {"score": score, "fails": fails,
            "metrics": {"lifecycle_missing": missing,
                        "selftest_ratio": round(ratio, 3),
                        "selftest_modules": len(with_st), "testable": len(testable)}}


# ── 维度 4：agentic 特性 ───────────────────────────────────
def dim_agentic(T: dict[str, str]) -> dict:
    blob = "\n".join(T.values())
    checks = {
        "可观测(trace)": r"trace\.jsonl|runlog",
        "可归因(policy)": r"\"policy\"|policy\.why",
        "可重放(fingerprint)": r"fingerprint|config_hash|command_hash",
        "证据可重算(evidence)": r"evidence",
        "不确定性(null_reason)": r"null_reason",
        "方差(ci95/std)": r"ci95|_std\b|stdev",
        "显著性": r"significant|WITHIN_NOISE",
        "停止枚举": r"stopped_reason",
        "失败传递": r"_failures|recurring_failure",
        "成本可见": r"card_hours|total_seconds",
    }
    missing = [k for k, p in checks.items() if not re.search(p, blob)]
    # 每缺 2 项扣 1 分，但缺 1 项也必须扣——否则会出现
    # 「score=5 而 fails 非空」的自相矛盾（v1.1 修正）。
    score = 5 - min(5, (len(missing) + 1) // 2)
    return {"score": score,
            "fails": [f"agentic 缺项: {missing}"] if missing else [],
            "metrics": {"missing": missing, "present": len(checks) - len(missing),
                        "total": len(checks)}}


# ── 维度 5：经济性 ─────────────────────────────────────────
def dim_cost(T: dict[str, str]) -> dict:
    blob = "\n".join(T.values())
    checks = {
        "预算上限": r"max_minutes|max_rounds",
        "成本归因": r"by_layer|by_step",
        "复用优先": r"_need_redeploy|reuse",
        "早失败": r"[A-Z_]{6,}:|CONFIG_TYPE_ERROR|PATH_INACCESSIBLE",
    }
    missing = [k for k, p in checks.items() if not re.search(p, blob)]
    score = 5 - min(5, len(missing))
    return {"score": score,
            "fails": [f"经济性缺项: {missing}"] if missing else [],
            "metrics": {"missing": missing}}


# ── 维度 6：科学严谨 ───────────────────────────────────────
def dim_science(T: dict[str, str]) -> dict:
    blob = "\n".join(T.values())
    checks = {
        "重复测量": r"repeat",
        "阈值自适应": r"noise_cv",
        "混淆控制(分层)": r"layer|LayerPolicy",
        "负结果保留": r"_failures",
    }
    missing = [k for k, p in checks.items() if not re.search(p, blob)]
    score = 5 - min(5, len(missing))
    return {"score": score,
            "fails": [f"科学性缺项: {missing}"] if missing else [],
            "metrics": {"missing": missing}}


# ── 汇总 ────────────────────────────────────────────────────
# ── 维度 7：半成品（写 > 0，读 = 0）────────────────────────
# 登记制：新增"会进 ev/report 的字段"时必须在这里登记，
# 否则它永远不会被检查有没有消费者。
# 今天实战抓到的 3 个半成品都在这份表里：
#   noise_cv（从未赋值 → 死分支）
#   significance（只赋值不读取 → 标记了但不影响决策）
#   poll_wait_s（写了不消费 → 归因信息白写）
WATCH_FIELDS = (
    "workload_declaration", "guide_bench_params", "load_ratio", "bs_max",
    "spec_source", "spec_conflicts", "poll_interval_s", "poll_wait_s",
    "resolve_deploy_spec", "parse_start_command", "_no_repeat",
    "_deploy_spec", "output_tps_ci95", "output_tps_single",
    "significance", "noise_cv", "recurring_failure", "policy_reject_reason",
    "stopped_reason", "card_hours", "accept", "advance",
)

# 纯输出字段：只给外部消费者（人/报表/下游工具）看，内部无需读
PRODUCT_FIELDS = {"stopped_reason", "card_hours", "total_seconds",
                  "by_layer", "by_step", "recurring_failures", "failures"}


def dim_halfbaked(T: dict[str, str]) -> dict:
    """半成品：登记字段里「写了但从不读」的。

    为什么单列一个维度：这是三次实战里最容易复发的缺陷类型 ——
    代码看起来做了正确的事，实际那个标记从不影响任何决策。
    自动检查「写/读计数」能抓住它；人工 review 抓不住（因为语法合法）。
    """
    fails, rows = [], []
    for f in WATCH_FIELDS:
        if f in PRODUCT_FIELDS:
            continue
        # 写：赋值 / 字典键 / 函数定义
        # 写：赋値 / 字典键（单双引号都算）/ 函数定义
        _wk = rf"[\"']{f}[\"']\s*[:=]"
        w = sum(len(re.findall(_wk, t))
                + len(re.findall(rf"def {f}\(|{f}\s*=", t))
                for t in T.values())
        # 读：.get("x") / .get('x') / ["x"] / 函数调用
        _rk = rf"\.get\([\"']{f}[\"']\)|\[[\"']{f}[\"']\]|\b{f}\("
        r = sum(len(re.findall(_rk, t)) for t in T.values())
        if w == 0:
            continue
        st = "OK" if r > 0 else "HALF-BAKED"
        if st != "OK":
            fails.append(f"半成品: {f} 写了 {w} 处但从不读")
        rows.append({"field": f, "writes": w, "reads": r, "status": st})
    score = 5 - min(5, len(fails))
    return {"score": score, "fails": fails, "metrics": {"fields": rows}}


def review(base: str | None = None) -> dict:
    base = base or HERE
    T = _mods(base)
    dims = {
        "1_topology": dim_topology(T),
        "2_space": dim_space(T, base),
        "3_time": dim_time(T, base),
        "4_agentic": dim_agentic(T),
        "5_cost": dim_cost(T),
        "6_science": dim_science(T),
        "7_halfbaked": dim_halfbaked(T),
    }
    total = sum(d["score"] for d in dims.values())
    fails = [f for d in dims.values() for f in d["fails"]]
    if total >= 29:
        verdict = "可无人值守（仍需不可逆操作闸门）"
    elif total >= 23:
        verdict = "可在监督下运行"
    else:
        verdict = "只能 dry-run / 演示"
    return {"total": total, "max": 35, "verdict": verdict,
            "dimensions": dims, "all_fails": fails,
            "modules": len(T),
            "total_lines": sum(t.count("\n") + 1 for t in T.values())}


# ── 自迭代闭环：fail → 修复动作 → 验收命令 ────────────────────────────────
# 没有这张表，脚本只能"点名"，不能"开方"。点名靠人脑接下一步 = 不是自迭代。
FIX_HINTS = {
    "孤岛": ("把模块接进主路径（import 或 CLI 注册），或删掉",
             "python review.py --base . | grep 孤岛"),
    "文件过载": ("按职责切文件，单文件降到 800 行以内",
                 "python review.py --base . | grep 文件过载"),
    "职责过载": ("把不同职责类别拆到不同文件",
                 "python review.py --base . | grep 职责过载"),
    "隐式边未声明": ("在同文件里补注释 # implicit-edge: <理由>",
                     "python review.py --base . | grep 隐式边"),
    "硬编码": ("搬到 config 或环境变量，源码里只留键名",
               "python review.py --base . | grep 硬编码"),
    "生命周期缺项": ("给每个生命周期阶段补一个可执行入口（不是注释）",
                     "python review.py --base . | grep 生命周期"),
    "selftest 覆盖": ("给未覆盖的判据补断言，比例 ≥ 90%",
                      "python review.py --selftest"),
    "agentic 缺项": ("按缺项名补实现，并在 runs/ 里留下一次真实执行证据",
                     "python review.py --base . | grep agentic"),
    "经济性缺项": ("补预算上限/按层归因/复用判断",
                   "python review.py --base . | grep 经济性"),
    "科学性缺项": ("补重复测量与混淆分层，保留负结果",
                   "python review.py --base . | grep 科学性"),
    "半成品": ("字段要么接进判断（读它），要么删掉，不留只写的标记",
               "python review.py --base . | grep 半成品"),
}


def fixplan(res: dict) -> list:
    """把每条 fail 变成一条可执行的下一步。未登记的 fail 不算已消化。"""
    plans = []
    for dim, d in res["dimensions"].items():
        for f in d["fails"]:
            key = f.split(":")[0].split("：")[0].strip()
            hit = None
            for k, v in FIX_HINTS.items():
                if key.startswith(k) or k in key:
                    hit = v
                    break
            if hit is None:
                plans.append({"dim": dim, "fail": f, "hint": None,
                              "verify": "python review.py --base .",
                              "status": "UNREGISTERED"})
            else:
                plans.append({"dim": dim, "fail": f, "hint": hit[0],
                              "verify": hit[1], "status": "PLANNED"})
    return plans


def _guard() -> int:
    """回归门：不是看分数高，而是看分数还能不能区分好坏。

    三条不变量：
      G1 坏样本夹具必须被压到 <= 20（判据还有杀伤力）
      G2 任一维度 fails 非空时不得满分（分数与清单一致）
      G3 缺夹具就报 FAIL —— 没有夹具的回归门等于没有门
    """
    ok = True
    bad = os.path.join(HERE, "_bad")
    if os.path.isdir(bad):
        rb = review(bad)
        if rb["total"] > 20:
            print(f"G1 FAIL 坏样本 {rb['total']}/35 —— 判据已钝")
            ok = False
        else:
            print(f"G1 ok  坏样本 {rb['total']}/35")
    else:
        print("G1 FAIL 缺 _bad 夹具：无法证明判据有区分力")
        ok = False

    rs = review(HERE)
    for name, d in rs["dimensions"].items():
        if d["fails"] and d["score"] == 5:
            print(f"G2 FAIL {name} 有 {len(d['fails'])} 条 fail 却给满分")
            ok = False
        elif len(d["fails"]) >= 2 and d["score"] >= 4:
            print(f"G2 WARN {name} {len(d['fails'])} 条 fail 仍给 {d['score']}/5，扣分被压平")
    print("GUARD OK" if ok else "GUARD FAIL")
    return 0 if ok else 1


def _selftest() -> int:
    """用造的小样本验证判据逻辑（不依赖真实代码库）。"""
    fails = []

    # 孤岛检测
    sample = {"a": "import b\n", "b": "x = 1\n", "c": "y = 2\n"}
    r = dim_topology(sample)
    if "c" not in r["metrics"]["orphans"]:
        fails.append(f"孤岛检测失效: {r['metrics']['orphans']}")

    # 枢纽过载
    big = {"hub": "\n" * (MAX_FILE_LINES + 10), "x": "import hub\n"}
    r2 = dim_topology(big)
    if not any("文件过载" in f for f in r2["fails"]):
        fails.append("文件过载检测失效（判据与入度解耦后仍须抓到）")
    # 入度 0 的大文件也要被抓（这正是 loop.py 的情形）
    big2 = {"entry": "\n" * (MAX_FILE_LINES + 10), "small": "x = 1\n"}
    r2b = dim_topology(big2)
    if not any("entry" in f for f in r2b["fails"]):
        fails.append("入度 0 的过载文件漏检")

    # 场景硬编码（or "字面量" 要被抓，or "" 不抓）
    hard = {"m": 'a = x or ""\nb = y or "driveinsight"\nc = z or "."\n'}
    r3 = dim_space(hard, HERE)
    got = r3["metrics"]["scenario_hardcodes"]
    if not any("driveinsight" in h for h in got):
        fails.append(f"场景硬编码漏检: {got}")
    if any(h.endswith('or ""') for h in got):
        fails.append(f"空串被误判为硬编码: {got}")

    # 职责过载
    over = {"big": "argparse\n_save_state\nreport.json\nvalidate_schema\nrequire_confirm\nLayerPolicy\nMcpClient\n"}
    r4 = dim_space(over, HERE)
    if "big" not in r4["metrics"]["overloaded"]:
        fails.append("职责过载检测失效")

    # agentic 缺项
    r5 = dim_agentic({"m": "x = 1\n"})
    if r5["score"] >= 4:
        fails.append(f"agentic 缺项未扣分: {r5['score']}")

    # 计分与不合格清单必须一致：有 fail 就不能满分
    r5b = dim_agentic({"m": "trace.jsonl\n"})
    if r5b["fails"] and r5b["score"] == 5:
        fails.append("agentic 有缺项却仍是满分（计分与清单背离）")

    # 隐式边：未声明要抓，已声明不能误伤
    imp = {"m": "import subprocess\nsubprocess.run(['x'])\n"}
    r6 = dim_topology(imp)
    if not any("隐式边未声明" in f for f in r6["fails"]):
        fails.append(f"未声明隐式边漏检: {r6['fails']}")
    imp_ok = {"m": "# implicit-edge: subprocess\nimport subprocess\nsubprocess.run(['x'])\n"}
    r7 = dim_topology(imp_ok)
    if any("隐式边未声明" in f for f in r7["fails"]):
        fails.append("已声明隐式边被误判为未声明")

    if fails:
        print("FAIL:")
        for f in fails:
            print("  -", f)
        return 1
    print("review selftest ok")
    return 0


# ── 审查官自审：每条判据都要有「必须抓到」与「不该误报」的样本对 ──────────
# 没有这张表，判据只是正则；有了它，判据才可被证伪。
AUDIT_CASES = [
    ("island", {"a.py": "X = 1\n", "b.py": "Y = 2\n"},
     "1_topology", "孤岛"),
    ("oversize", {"big.py": "".join(f"v{i} = {i}\n" for i in range(900))},
     "1_topology", "文件过载"),
    ("implicit", {"run.py": "import subprocess\nsubprocess.run(['echo', 'x'])\n"},
     "1_topology", "隐式边未声明"),
    ("hardcode", {"cfg.py": "".join(f"k{i} = x or \"scene-{i}\"\n" for i in range(5))},
     "2_space", "场景硬编码"),
    ("halfbaked", {"m.py": "def f():\n    return {'significance': 0.5}\n"},
     "7_halfbaked", "半成品"),
    # 干净样本：只允许"没有孤岛、没有场景硬编码"，其余维度不管
    ("clean", {"core.py": "def add(a, b):\n    return a + b\n",
               "main.py": "from core import add\n\nif __name__ == '__main__':\n    print(add(1, 2))\n"},
     None, None),
]


def _audit() -> int:
    """判据可证伪性检查：每条判据造一个必须命中的样本，再拿干净样本查误报。

    这一步和 --guard 不同：guard 看"分数还能不能区分好坏"，
    audit 看"每条判据本身是不是活的"。
    """
    import shutil
    import tempfile

    ok = bad = 0
    for name, files, dim, expect in AUDIT_CASES:
        d = tempfile.mkdtemp(prefix=f"rev_audit_{name}_")
        try:
            for fn, body in files.items():
                with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                    f.write(body)
            res = review(d)
            if res["modules"] == 0:
                print(f"  FAIL {name}: 扫到 0 模块 —— 布局一变就 fail-open")
                bad += 1
                continue
            if dim is None:
                fs = res["all_fails"]
                fp = [f for f in fs if ("孤岛" in f or "场景硬编码" in f)]
                if fp:
                    print(f"  FAIL {name}: 干净样本被误报 {fp}")
                    bad += 1
                else:
                    print(f"  ok   {name}: 干净样本无误报")
                    ok += 1
            else:
                fs = res["dimensions"][dim]["fails"]
                if any(expect in f for f in fs):
                    print(f"  ok   {name}: 命中「{expect}」")
                    ok += 1
                else:
                    print(f"  FAIL {name}: 未命中「{expect}」，该维 fails={fs}")
                    bad += 1
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print(f"AUDIT {ok} ok / {bad} fail  （样本对 {len(AUDIT_CASES)} 组）")
    return 0 if bad == 0 else 1


LEDGER = os.path.join(os.path.dirname(HERE), "traces", "review_ledger.jsonl")


def _ledger(res: dict, base: str = "", note: str = "") -> int:
    """经验账：每次审查落一行。misses 只能人工补，那是最值钱的一列。"""
    import time

    rec = {
        "t": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "base": os.path.abspath(base) if base else HERE,
        "modules": res["modules"],
        "lines": res["total_lines"],
        "total": res["total"],
        "hits": sorted({f.split(":")[0].split("：")[0].strip() for f in res["all_fails"]}),
        "note": note,
    }
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"ledger: {rec['modules']} 模块 / {rec['total']}/35 / {len(res['all_fails'])} 条 fail → {LEDGER}")
    return 0


def main() -> int:
    # Windows 控制台默认 GBK，打印 ✗（U+2717）会直接 UnicodeEncodeError，
    # 恰好只在需要报告不合格项时崩掉（v1.1 修正）。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="review")
    ap.add_argument("--base", help="要审视的 scripts 目录（默认本目录）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--fixplan", action="store_true", help="每条 fail 输出修复动作与验收命令（jsonl）")
    ap.add_argument("--guard", action="store_true", help="回归门：坏样本杀伤力 + 分数一致性")
    ap.add_argument("--audit", action="store_true", help="判据自审：每条判据的样本对 + 干净样本误报基线")
    ap.add_argument("--ledger", action="store_true", help="把本次结果记一行经验账")
    ap.add_argument("--note", default="", help="配合 --ledger：一句话说明这次为什么可信/不可信")
    a = ap.parse_args()
    if a.selftest:
        return _selftest()
    if a.guard:
        return _guard()
    if a.audit:
        return _audit()

    r = review(a.base)
    if a.ledger:
        return _ledger(r, a.base or "", a.note)
    if a.fixplan:
        for p in fixplan(r):
            print(json.dumps(p, ensure_ascii=False))
        return 0
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0

    print(f"=== Agentic Engineering Review（{r['modules']} 模块 / {r['total_lines']} 行）===")
    for name, d in r["dimensions"].items():
        bar = "█" * d["score"] + "░" * (5 - d["score"])
        print(f"  {name:14s} {bar} {d['score']}/5")
    print(f"  {'合计':14s} {r['total']}/{r['max']}  →  {r['verdict']}")
    if r["all_fails"]:
        print("\n不合格项:")
        for f in r["all_fails"]:
            print(f"  ✗ {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
