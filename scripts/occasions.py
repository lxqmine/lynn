"""运行时判据：过程论的四个检查位置。

输入是 probe.py 写出来的 trace.jsonl，输出是可反驳的断言（不是分数）。

四条判据都基于同一件事：**一个事态必须能被别的环节接住**。
接不住的产出、没进去的摄入、没记下来的当下、没留痕的副作用——
这四种都是"事态发生了但等于没发生"，静态扫描一条都看不见。

用法：
    python scripts/probe.py --path trace.jsonl       # 先跑被测程序，让它写 trace
    python scripts/occasions.py --path trace.jsonl   # 再判
    python scripts/occasions.py --demo               # 造八个样本自检
"""

from __future__ import annotations

import argparse
import json
import os
import sys

RULES = {
    "unsatisfied": "悬空满足：事态产出了东西，但没有任何事态摄入它",
    "negative": "否定摄入：有一次该做的摄入被静默跳过",
    "immediate": "当下摄入：读了物理材料却没记录值，这段不可重放",
    "occult": "隐匿事态：有副作用，但没留下任何产出",
    "dangling": "摄入悬空：声明用了某个产出，但那个事态不存在",
}


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise SystemExit(f"{path}:{ln} 不是合法 JSON：{e}")
    return rows


def _f(rule, subject, evidence, because, level="medium"):
    return {
        "rule": rule,
        "subject": subject,
        "evidence": evidence,
        "because": because,
        "level": level,
        "auto": "可自动",
    }


def analyze(rows):
    by_id = {r["occ"]: r for r in rows}
    consumed = {}
    for r in rows:
        for u in r.get("used", []):
            consumed.setdefault(u["from"], []).append(r["occ"])

    out = []
    for r in rows:
        oid, name = r["occ"], r["name"]

        # C1 悬空满足：有产出，没人接
        # 末端事态（terminal=True）的产出天然没有下游——那不是悬空，是收尾。
        # 这条是判据的失效条件：忘标 terminal 就会误报，标错就会漏报。
        if (r.get("out") and not consumed.get(oid)
                and not r.get("err") and not r.get("terminal")):
            keys = [o["key"] for o in r["out"]]
            out.append(_f("unsatisfied", name,
                          {"occ": oid, "outputs": keys},
                          f"产出 {keys} 在整份 trace 里没有任何 used 指向它；"
                          f"要么是死代码，要么是另一半还没接上"))

        # C2 否定摄入
        skips = [i for i in r.get("in", []) if i["kind"] == "skipped"]
        if skips:
            out.append(_f("negative", name,
                          {"occ": oid, "skipped": [i["key"] for i in skips],
                           "why": [i.get("preview") for i in skips]},
                          "这些材料本该进事态却没进；事态照常结束，所以日志里不会有异常"))

        # C3 当下摄入：物理材料但没记值
        unrecorded = [i for i in r.get("in", [])
                      if i.get("physical") and not i.get("recorded")]
        if unrecorded:
            out.append(_f("immediate", name,
                          {"occ": oid,
                           "inputs": [f"{i['kind']}:{i['key']}" for i in unrecorded]},
                          "物理摄入没有记录值，这段跑完就只能\"再跑一遍看看\"，不能复现"))

        # C4 隐匿事态：有副作用、无产出、无异常
        if r.get("side") and not r.get("out") and not r.get("err"):
            out.append(_f("occult", name, {"occ": oid},
                          "声明了有副作用却没有任何产出记录；"
                          "副作用发生后无人知晓，出事时无法定位是哪一次"))

        # 摄入悬空：引用了不存在的产出
        for u in r.get("used", []):
            if u["from"] not in by_id:
                out.append(_f("dangling", name,
                              {"occ": oid, "used": u["from"]},
                              "引用的上游事态不在这份 trace 里；"
                              "要么跨文件没合并，要么那个产出根本没生成"))
    return out


def show(findings):
    if not findings:
        print("findings: 0（这四类毛病没出现，不等于没有别的毛病）")
        return
    for r in findings:
        print(f"[{r['level']}/{r['auto']}] {r['rule']} {r['subject']}")
        print(f"    {r['because']}")
        print(f"    evidence: {json.dumps(r['evidence'], ensure_ascii=False)}")
    print(f"共 {len(findings)} 条")


# ---------------- 自检样本 ----------------

def _bad_trace():
    """四种病各一例，外加一次悬空引用。"""
    return [
        {"occ": "a1", "name": "load_prices", "phase": "end", "t": 0, "ms": 1, "side": False,
         "tags": [], "err": None,
         "in": [{"kind": "file", "key": "prices.csv", "physical": True,
                 "recorded": True, "preview": "prices.csv"}],
         "out": [{"key": "rows", "preview": "1200"}], "used": []},
        # 悬空满足：没人用 a1
        {"occ": "a2", "name": "decide", "phase": "end", "t": 0, "ms": 2, "side": False,
         "tags": [], "err": None,
         "in": [{"kind": "clock", "key": "now", "physical": True,
                 "recorded": False, "preview": None}],   # 当下摄入
         "out": [{"key": "orders", "preview": "3"}], "used": []},
        {"occ": "a3", "name": "risk_check", "phase": "end", "t": 0, "ms": 0, "side": False,
         "tags": [], "err": None,
         "in": [{"kind": "skipped", "key": "预交易风控", "physical": False,
                 "recorded": False, "preview": "超时，跳过"}],   # 否定摄入
         "out": [{"key": "ok", "preview": "True"}], "used": [{"from": "a2", "key": "orders"}]},
        {"occ": "a4", "name": "send_alert", "phase": "end", "t": 0, "ms": 1, "side": True,
         "tags": [], "err": None, "terminal": True, "in": [],
         "out": [], "used": [{"from": "a9", "key": "msg"}]},   # 隐匿 + 悬空引用
    ]


def _good_trace():
    """同样四步，每步都接上了。"""
    return [
        {"occ": "b1", "name": "load_prices", "phase": "end", "t": 0, "ms": 1, "side": False,
         "tags": [], "err": None,
         "in": [{"kind": "file", "key": "prices.csv", "physical": True,
                 "recorded": True, "preview": "prices.csv"}],
         "out": [{"key": "rows", "preview": "1200"}], "used": []},
        {"occ": "b2", "name": "decide", "phase": "end", "t": 0, "ms": 2, "side": False,
         "tags": [], "err": None,
         "in": [{"kind": "clock", "key": "now", "physical": True,
                 "recorded": True, "preview": "2026-12-09T22:00:00"}],
         "out": [{"key": "orders", "preview": "3"}], "used": [{"from": "b1", "key": "rows"}]},
        {"occ": "b3", "name": "risk_check", "phase": "end", "t": 0, "ms": 0, "side": False,
         "tags": [], "err": None, "in": [],
         "out": [{"key": "ok", "preview": "True"}], "used": [{"from": "b2", "key": "orders"}]},
        {"occ": "b4", "name": "send_alert", "phase": "end", "t": 0, "ms": 1, "side": True,
         "tags": [], "err": None, "terminal": True, "in": [],
         "out": [{"key": "sent", "preview": "1"}], "used": [{"from": "b3", "key": "ok"}]},
    ]


def demo():
    bad, good = analyze(_bad_trace()), analyze(_good_trace())
    got = sorted(r["rule"] for r in bad)
    want = ["dangling", "immediate", "negative", "occult",
            "unsatisfied", "unsatisfied"]
    ok = got == want
    print(f"坏样本命中：{got}")
    print(f"期望      ：{want}  -> {'ok' if ok else 'FAIL'}")
    print(f"好样本 findings: {len(good)}  -> {'ok' if not good else 'FAIL ' + str(good)}")
    return 0 if ok and not good else 1


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="occasions")
    ap.add_argument("--path", default="trace.jsonl")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()

    if a.demo:
        return demo()

    if not os.path.isfile(a.path):
        print(f"找不到 {a.path}；先让被测程序用 probe.Recorder 写一份")
        return 2
    rows = load(a.path)
    findings = analyze(rows)
    if a.json:
        print(json.dumps({"path": a.path, "occasions": len(rows),
                          "findings": findings}, ensure_ascii=False, indent=1))
        return 0
    print(f"=== occasions  {a.path}  {len(rows)} 个事态")
    show(findings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
