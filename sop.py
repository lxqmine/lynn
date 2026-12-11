#!/usr/bin/env python3
"""sop.py — 标准操作流程的唯一入口。

    python sop.py check              改完就跑，七项体检
    python sop.py check --json       同上，机器可读
    python sop.py claim "一句话"      记一条待验证断言（进 .sdd/claims.jsonl）
    python sop.py week               周结账：经验攒到哪、谁的 draft 等人点头

为什么要有这个文件
------------------
七个体检脚本各自能跑，但"跑哪些、什么顺序、什么算过"一旦靠记忆，
下一个人（或下一个 agent）就会挑软的那几个跑，然后宣布干净。
这里把顺序、阈值、总判定写死，改它要改版本号。

三档判定
--------
PASS   跑了，且在阈值内
WARN   跑了，超阈值但不阻断（有明确的下一步）
FAIL   跑了，阻断
SKIP   没跑或跑了但样本为空 —— **SKIP 不是 PASS**，它表示"这次没测"
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable or "python"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")

# 下一步最小动作：按失败项给一条能当天做完的事，不给"建议改进"这种虚的
NEXT = {
    "blind": "补 blind_spot 的 evidence，或把它显式标成 C 档并写进失效条件；目标降到 5% 以下",
    "views_v4": "env/evo/time 三个视角还没有抽取器：先给 env（os.environ / package.json）写 20 行",
    "views_v3": "在 manual/edges.tsv 里手写跨视角边（serves/schedules/reads/records），先凑 10 条",
    "flow": "建 proposals/ 目录，把这次改动写成 claim.md + repro.md + diff.md 三件套",
    "judge": "逐条看 findings：真问题进 proposals/，误报进 kb/cases.jsonl 标 false_positive",
    "concepts": "concepts.py --check 列哪一条，就补哪一条的观察面或失效条件",
}


def run(*args, timeout=180):
    try:
        p = subprocess.run([PY, *args], cwd=HERE, capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           env=ENV, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"超时 {timeout}s"
    except Exception as e:  # noqa: BLE001
        return 125, f"{type(e).__name__}: {e}"


def _json_tail(out):
    """从输出里抠最后一个 JSON 块（工具会先打人话再打 JSON）。"""
    i = out.find("{")
    if i < 0:
        return None
    try:
        return json.loads(out[i:])
    except Exception:
        return None


def step_scan():
    rc, out = run("tools/scan.py", "--base", ".", "--out", "out/edges.json", "--stats")
    if rc != 0 or not os.path.exists(os.path.join(HERE, "out/edges.json")):
        return "FAIL", f"scan 跑挂 rc={rc}", "blind"
    d = json.load(open(os.path.join(HERE, "out/edges.json"), encoding="utf-8"))
    n, b = len(d.get("edges", [])), len(d.get("blind_spots", []))
    cross = sum(1 for e in d.get("edges", []) if e.get("view") == "cross")
    rate = b / (n + b) if (n + b) else 0.0
    lvl = "PASS" if rate <= 0.05 else "FAIL"
    return lvl, f"{n} 边 / 盲点 {b} ({rate*100:.1f}%) / 人工边 {cross}", "blind"


def step_views():
    rc, out = run("judge/check_views.py", "--edges", "out/edges.json")
    rows = [ln for ln in out.splitlines() if ln.startswith("V")]
    if not rows:
        return "FAIL", "check_views 没输出", "views_v4"
    worst = "PASS"
    for ln in rows:
        if " FAIL " in ln:
            worst = "FAIL"
        elif "NOT_IMPLEMENTED" in ln and worst == "PASS":
            worst = "FAIL"
        elif " WARN " in ln and worst == "PASS":
            worst = "WARN"
    # 每行形如 "V2 盲点比例       FAIL    9/137 = 6.6%..."，第二个 token 开始是中文名，
    # 名字长度不定，所以取"看起来像判定等级"的那个 token，比按下标取稳。
    LV = ("PASS", "FAIL", "WARN", "NOT_IMPLEMENTED")
    brief = " / ".join(
        f"{t[0]}:{next((x for x in t if x in LV), '?')}" for t in (ln.split() for ln in rows)
    )
    hint = "views_v4" if "NOT_IMPLEMENTED" in out else "views_v3"
    return worst, brief, hint


def step_flow():
    rc, out = run("judge/check_flow.py", "--repo", ".", "--edges", "out/edges.json")
    # 空过检测：四条都是"0 条"时，说明流程还没被使用，PASS 是假的
    zeros = out.count("0 条") + out.count(" 0 ")
    if zeros >= 4 and "PASS" in out:
        return "SKIP", "F1–F4 全 0 条（没有 proposals/ 与 .sdd/），流程未被使用", "flow"
    lvl = "PASS" if rc == 0 else "FAIL"
    first = next((ln.strip() for ln in out.splitlines() if ln.strip().startswith("F")), "")
    return lvl, first[:70], "flow"


def step_judge():
    rc, out = run("scripts/audit.py")
    if rc == 2:
        return "FAIL", "audit 跑挂", "judge"
    n = out.count("[")
    lvl = "PASS" if "findings: 0" in out else "WARN"
    head = next((ln.strip() for ln in out.splitlines() if "模块" in ln), "")
    return lvl, f"{head} · findings {n if n else 0}", "judge"


def step_concepts():
    rc, out = run("scripts/concepts.py", "--check")
    lvl = "PASS" if rc == 0 else "FAIL"
    return lvl, out.strip().splitlines()[-1][:80] if out.strip() else "无输出", "concepts"


def step_occasions():
    rc, out = run("scripts/occasions.py", "--demo")
    bad = out.count("negative") + out.count("unsatisfied") + out.count("occult") + out.count("immediate") + out.count("dangling")
    ok = "坏" in out and "好" in out
    lvl = "PASS" if rc == 0 and bad >= 3 else "FAIL"
    return lvl, f"坏样本命中 {bad} 条 / rc={rc}", "concepts" if lvl != "PASS" else None


def step_bench():
    rc, out = run("scripts/bench.py")
    ok = "不符合预期" in out and "0 个不符合预期" in out
    lvl = "PASS" if ok else ("FAIL" if rc != 0 else "WARN")
    tail = [ln for ln in out.splitlines() if "案例" in ln]
    return lvl, (tail[-1].strip()[:70] if tail else f"rc={rc}"), None


STEPS = [
    ("scan", step_scan),
    ("views", step_views),
    ("flow", step_flow),
    ("judge", step_judge),
    ("concepts", step_concepts),
    ("occasions", step_occasions),
    ("bench", step_bench),
]


def do_check(as_json=False):
    rows, hints = [], []
    for name, fn in STEPS:
        try:
            lvl, detail, hint = fn()
        except Exception as e:  # noqa: BLE001
            lvl, detail, hint = "FAIL", f"{type(e).__name__}: {e}", None
        rows.append({"step": name, "level": lvl, "detail": detail})
        if hint and lvl != "PASS":
            hints.append(hint)

    if any(r["level"] == "FAIL" for r in rows):
        total = "FAIL"
    elif any(r["level"] == "WARN" for r in rows):
        total = "WARN"
    elif any(r["level"] == "SKIP" for r in rows):
        total = "SKIP"          # 有没测的，就不许说干净
    else:
        total = "PASS"

    if as_json:
        print(json.dumps({"rows": rows, "total": total,
                          "next": [NEXT.get(h, h) for h in hints[:3]]},
                         ensure_ascii=False, indent=1))
        return 0 if total == "PASS" else 1

    w = max(len(r["step"]) for r in rows) + 2
    print(f"=== SOP check  {HERE}")
    for r in rows:
        print(f"  {r['step'].ljust(w)} {r['level'].ljust(5)} {r['detail']}")
    print(f"\n总判定：{total}")
    if hints:
        print("下一步最小动作：")
        for h in dict.fromkeys(hints[:3]):
            print(f"  - {NEXT.get(h, h)}")
    return 0 if total == "PASS" else 1


def do_claim(text):
    d = os.path.join(HERE, ".sdd")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "claims.jsonl")
    rec = {"t": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
           "claim": text, "condition": "", "invalidates": "", "expires_d": "",
           "verdict": "open"}
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"记下：{text}\n  → {p}")
    print("  condition / invalidates / expires_d 三项空着，F1 会判红；补完才算真断言。")
    return 0


def do_week():
    rc, out = run("scripts/integrate.py", "--stats")
    print("=== 经验攒到哪 ===")
    print(out.strip())
    d = os.path.join(HERE, "drafts")
    names = sorted(os.listdir(d)) if os.path.isdir(d) else []
    print(f"\n=== 等人点头的 draft：{len(names)} ===")
    for n in names:
        print(f"  - {n}")
    print("\n升格只认计数（3 次同谓词 → draft；2 仓 5 次命中且误报 ≤1 → rule），不认感觉。")
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="sop")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--json", action="store_true")
    cl = sub.add_parser("claim")
    cl.add_argument("text")
    sub.add_parser("week")
    a = ap.parse_args()
    if a.cmd == "check":
        return do_check(a.json)
    if a.cmd == "claim":
        return do_claim(a.text)
    return do_week()


if __name__ == "__main__":
    sys.exit(main())
