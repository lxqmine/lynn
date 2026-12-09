#!/usr/bin/env python3
"""kb_merge — 检查官知识库的合入、召回与体检。

它不做"智能合并"。合并是有损操作，机器只能做机械部分：
去重、按 id 归并版本、报冲突。判断"该不该并"永远是人。

用法:
  python kb_merge.py --stats               # 有多少条、分别什么状态
  python kb_merge.py --merge               # kb/*.jsonl + drafts/*.jsonl → kb/merged.jsonl
  python kb_merge.py --recall prev_        # 按 signal 召回（看见某形状才想起某条）
  python kb_merge.py --tension             # 列出互相矛盾的条目
  python kb_merge.py --stale 90            # 超过 N 天没被召回的
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)          # 项目根；数据在根，代码在 scripts/
KB = os.path.join(ROOT, "kb")
DRAFTS = os.path.join(ROOT, "drafts")
MERGED = os.path.join(KB, "merged.jsonl")
KINDS = ("rules", "cases", "verdicts")


def _load(paths):
    out = []
    for p in paths:
        if not os.path.exists(p):
            continue
        for i, line in enumerate(open(p, encoding="utf-8"), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                print(f"  warn {os.path.basename(p)}:{i} 解析失败 {e}")
                continue
            rec.setdefault("_file", os.path.basename(p))
            out.append(rec)
    return out


def _all():
    return _load([os.path.join(KB, f"{k}.jsonl") for k in KINDS]
                 + sorted(glob.glob(os.path.join(DRAFTS, "*.jsonl"))))


def _key(rec):
    return rec.get("id") or f"NOID:{rec.get('title','')}"


def stats():
    recs = _all()
    by_kind, by_status = {}, {}
    for r in recs:
        by_kind[r.get("kind", "?")] = by_kind.get(r.get("kind", "?"), 0) + 1
        by_status[r.get("status", "?")] = by_status.get(r.get("status", "?"), 0) + 1
    print(f"条目 {len(recs)}  形态 {by_kind}")
    print(f"状态 {by_status}")
    used = [(r.get("used", 0), r["id"]) for r in recs if r.get("id")]
    used.sort(reverse=True)
    if used:
        print("被召回最多:", ", ".join(f"{i}({n})" for n, i in used[:5]))
    never = [r["id"] for r in recs if r.get("id") and not r.get("used")]
    print(f"从未被召回的 {len(never)} 条" + (f": {', '.join(never[:6])}" if never else ""))
    return 0


def merge():
    recs = _all()
    by_id, conflicts, dup_title = {}, [], {}
    for r in recs:
        k = _key(r)
        dup_title.setdefault(r.get("title", ""), []).append(k)
        if k not in by_id:
            by_id[k] = r
            continue
        old, new = by_id[k], r
        ov, nv = int(old.get("version", 1)), int(new.get("version", 1))
        if nv > ov:
            new["version"] = nv
            new["superseded"] = old
            by_id[k] = new
        elif nv == ov and json.dumps(old, sort_keys=True, ensure_ascii=False) != \
                json.dumps(new, sort_keys=True, ensure_ascii=False):
            conflicts.append((k, old.get("_file"), new.get("_file")))
    dup = {t: ks for t, ks in dup_title.items() if t and len(set(ks)) > 1}
    with open(MERGED, "w", encoding="utf-8") as f:
        for k in sorted(by_id):
            r = {kk: vv for kk, vv in by_id[k].items() if not kk.startswith("_")}
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"merge: {len(recs)} 条 → {len(by_id)} 条唯一")
    if conflicts:
        print(f"  ! 同版本冲突 {len(conflicts)} 组（需人工判）:")
        for k, a, b in conflicts:
            print(f"    {k}: {a} vs {b}")
    if dup:
        print(f"  ! 同标题不同 id {len(dup)} 组（应合并）:")
        for t, ks in list(dup.items())[:8]:
            print(f"    {t}: {sorted(set(ks))}")
    return 0


def recall(word):
    hits = []
    for r in _all():
        sig = r.get("signal") or []
        blob = " ".join([r.get("title", ""), r.get("claim", ""), r.get("say", ""),
                         r.get("detect", ""), " ".join(sig)])
        if word.lower() in blob.lower() or any(word.lower() in s.lower() for s in sig):
            hits.append(r)
    if not hits:
        print(f"recall '{word}': 无命中")
        return 0
    print(f"recall '{word}': {len(hits)} 条")
    for r in hits:
        print(f"  [{r.get('kind')}] {r['id']} — {r.get('title','')}")
        line = r.get("claim") or r.get("why") or r.get("say") or ""
        if line:
            print(f"      {line}")
        fw = r.get("fail_when")
        if fw:
            print(f"      失效: {fw}")
    return 0


def tension():
    recs = [r for r in _all() if r.get("kind") == "rule"]
    pairs = []
    for i, a in enumerate(recs):
        for b in recs[i + 1:]:
            sa, sb = set(a.get("signal") or []), set(b.get("signal") or [])
            if sa & sb:
                pairs.append((a["id"], b["id"], sorted(sa & sb)))
    if not pairs:
        print("tension: 没有共享 signal 的判据对")
        return 0
    print(f"tension: {len(pairs)} 组共享信号（看它们是否互斥）")
    for a, b, s in pairs:
        print(f"  {a} <-> {b}  共同信号 {s}")
    return 0


def stale(days):
    cut = dt.date.today() - dt.timedelta(days=days)
    out = []
    for r in _all():
        s = r.get("since")
        try:
            d = dt.date.fromisoformat(s)
        except (TypeError, ValueError):
            continue
        if d < cut and not r.get("used"):
            out.append((r["id"], s))
    print(f"stale: {len(out)} 条超过 {days} 天且从未被召回")
    for i, s in out[:20]:
        print(f"  {i} ({s})")
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="kb_merge")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--recall", metavar="WORD")
    ap.add_argument("--tension", action="store_true")
    ap.add_argument("--stale", type=int, metavar="DAYS")
    a = ap.parse_args()
    if a.stats:
        return stats()
    if a.merge:
        return merge()
    if a.recall:
        return recall(a.recall)
    if a.tension:
        return tension()
    if a.stale:
        return stale(a.stale)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
