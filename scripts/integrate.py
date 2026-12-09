"""integrate — 把零散观察攒成判据。

问题：一次观察说明不了一条规律。真实情况是同一个信号在不同地方反复冒头，
每次都不足以立成判据，攒到某个量之后才突然清楚"这是一件事"。

所以这里不做"看到就记"，做三件事：
  1. 攒：每个信号记一次出现（见了几次、其中几次被证实）
  2. 忘：老观察按半衰期打折，去年见过三次不如这个月见过两次
  3. 升：有效计数够了、命中率够高，才起草一条 rule 进 drafts/

起草出来的东西带 status=draft，必须有人看一遍改成 active 才算数。
自动化的部分只到"把它摆到桌上"，不到"相信它"。

    python integrate.py --note prev_close --hit          # 记一次，被证实
    python integrate.py --note prev_close               # 记一次，未被证实
    python integrate.py --stats                          # 看现在攒了什么
    python integrate.py --drafts                         # 够格的起草成 rule
    python integrate.py --highlights                     # 长期准的、长期不准的
"""
import argparse
import json
import math
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)          # 项目根；数据在根，代码在 scripts/
TAILS = os.path.join(ROOT, "kb", "tails.jsonl")
DRAFTS = os.path.join(ROOT, "drafts")
HALF_LIFE_DAYS = 14.0      # 两周前的观察打对折
PROMOTE_SEEN = 3.0         # 有效观察次数门槛（衰减后）
PROMOTE_RATE = 0.5         # 命中率门槛


def _load():
    if not os.path.exists(TAILS):
        return []
    out = []
    with open(TAILS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _save(rows):
    os.makedirs(os.path.dirname(TAILS), exist_ok=True)
    with open(TAILS, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _today():
    return time.strftime("%Y-%m-%d")


def _age_days(d):
    try:
        then = time.mktime(time.strptime(d, "%Y-%m-%d"))
        return max(0.0, (time.time() - then) / 86400.0)
    except (ValueError, OverflowError):
        return 0.0


def _weight(d):
    return 0.5 ** (_age_days(d) / HALF_LIFE_DAYS)


def note(signal, hit, text=""):
    """记一次观察。同一个信号同一天记多次会合并成一条计数。"""
    rows = _load()
    day = _today()
    for r in rows:
        if r["signal"] == signal and r["day"] == day:
            r["seen"] += 1
            r["hits"] += 1 if hit else 0
            if text and text not in r.setdefault("notes", []):
                r["notes"].append(text)
            _save(rows)
            return r
    r = {"signal": signal, "day": day, "seen": 1, "hits": 1 if hit else 0,
         "notes": [text] if text else []}
    rows.append(r)
    _save(rows)
    return r


def aggregate():
    """按信号汇总：衰减后的有效观察数、命中数、命中率。"""
    per = {}
    for r in _load():
        w = _weight(r["day"])
        d = per.setdefault(r["signal"], {"seen": 0.0, "hits": 0.0,
                                         "raw_seen": 0, "raw_hits": 0,
                                         "days": set(), "notes": []})
        d["seen"] += w * r["seen"]
        d["hits"] += w * r["hits"]
        d["raw_seen"] += r["seen"]
        d["raw_hits"] += r["hits"]
        d["days"].add(r["day"])
        for n in r.get("notes", []):
            if n not in d["notes"]:
                d["notes"].append(n)
    for d in per.values():
        d["rate"] = (d["hits"] / d["seen"]) if d["seen"] else 0.0
        d["ready"] = d["seen"] >= PROMOTE_SEEN and d["rate"] >= PROMOTE_RATE
        d["days"] = sorted(d["days"])
    return per


def stats():
    per = aggregate()
    if not per:
        print("还没有积累。用 --note <信号> [--hit] 记第一次。")
        return
    print(f"{'信号':<24}{'有效次数':<10}{'命中率':<8}{'跨度':<12}{'状态'}")
    print("-" * 70)
    for sig, d in sorted(per.items(), key=lambda kv: -kv[1]["seen"]):
        span = f"{d['days'][0]}~{d['days'][-1]}" if len(d["days"]) > 1 else d["days"][0]
        state = "可升格" if d["ready"] else ("缺次数" if d["seen"] < PROMOTE_SEEN else "命中率不够")
        print(f"{sig:<24}{d['seen']:<10.2f}{d['rate']:<8.2f}{span:<12}{state}")
    print(f"\n门槛：有效次数 ≥{PROMOTE_SEEN} 且命中率 ≥{PROMOTE_RATE}；半衰期 {HALF_LIFE_DAYS:.0f} 天")


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def drafts():
    per = aggregate()
    ready = {k: v for k, v in per.items() if v["ready"]}
    if not ready:
        print("没有够格的信号。")
        return 0
    os.makedirs(DRAFTS, exist_ok=True)
    n = 0
    for sig, d in ready.items():
        path = os.path.join(DRAFTS, f"D-{_slug(sig)}.jsonl")
        rec = {
            "id": f"D-{_slug(sig)}",
            "kind": "rule",
            "title": f"[待写] 关于 {sig} 的规律",
            "signal": [sig],
            "claim": "TODO：用一句话写清这条规律成立的条件。观察够了不等于话说得清。",
            "bad": "TODO：举一个违反它的真实片段。",
            "good": "TODO：举一个遵守它的真实片段。",
            "fail_when": "TODO：写清什么时候它不成立。",
            "since": _today(),
            "status": "draft",
            "version": 1,
            "src": f"integrate: {sig} 有效{d['seen']:.1f}次/命中率{d['rate']:.2f}",
            "evidence": {"seen": round(d["seen"], 2), "rate": round(d["rate"], 2),
                         "days": d["days"], "notes": d["notes"][:6]},
        }
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        n += 1
        print(f"起草 {rec['id']}  ← {sig}  {d['seen']:.1f}次 / {d['rate']:.2f}")
    print(f"\n{n} 条进 drafts/。改成 active 之前它还不算数。")
    return 0


def highlights(ledger=None):
    """长期准的、长期不准的。靠批次记录，不靠单次印象。"""
    path = ledger or os.path.join(ROOT, "traces", "field.jsonl")
    if not os.path.exists(path):
        print("没有实战账。先跑 bench.py 或往 field.jsonl 记一轮。")
        return
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    if not rows:
        print("实战账是空的。")
        return
    tot_f = sum(r.get("findings", 0) for r in rows)
    tot_t = sum(r.get("true", 0) for r in rows)
    print(f"实战 {len(rows)} 轮，{tot_f} 条输出，{tot_t} 条为真")
    print(f"历史精确率 {tot_t/tot_f:.2f}" if tot_f else "无输出")
    last = rows[-1]
    print(f"最近一轮 {last.get('version')}: {last.get('true')}/{last.get('findings')}"
          f"   ({last.get('note','')[:40]})")
    if tot_f and tot_t / tot_f < 0.8:
        print("\n注意：累计精确率低于 0.8。这个数包含已经修掉的旧缺陷，")
        print("      要判断现在好不好，看最近一轮，不要看这个总数。")
    print("\n判据级别的高亮还没有数据：只有 mvf 一个项目，分不出谁长期准谁长期不准。")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="integrate")
    ap.add_argument("--note")
    ap.add_argument("--hit", action="store_true")
    ap.add_argument("--text", default="")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--drafts", action="store_true")
    ap.add_argument("--highlights", action="store_true")
    a = ap.parse_args()
    if a.note:
        r = note(a.note, a.hit, a.text)
        print(f"{a.note}: 今天 {r['seen']} 次，命中 {r['hits']} 次")
        return 0
    if a.stats:
        stats()
        return 0
    if a.drafts:
        return drafts()
    if a.highlights:
        highlights()
        return 0
    stats()
    return 0


if __name__ == "__main__":
    sys.exit(main())
