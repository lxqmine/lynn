#!/usr/bin/env python3
"""judge/check_flow.py — 流程合规检查（F1–F4）。

SOP 在 SPEC/04_flow.md：发现 → 提案（三件套）→ 复现 → 评审（verified_by ≠ author）→ 合并。
工具只查"可机器判"的部分，不查"想得对不对"。

F1 每条例被 proposals/ 或 .sdd/change.json 记账
F2 提案三件套齐（claim / repro / diff）
F3 已合并的提案有 verified_by 且 ≠ author
F4 到期未判的断言数（读 .sdd/claims.jsonl 或 /api/v1/claims），>0 记 warn

用法：python judge/check_flow.py --repo . [--edges out/edges.json] [--json]
"""
import argparse
import glob
import json
import os
import sys


def load_json(p, default):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def load_jsonl(p):
    out = []
    if not os.path.exists(p):
        return out
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            out.append({"__bad__": line[:80]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--edges", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    results = []

    # F1 变更是否记账
    change = load_json(os.path.join(repo, ".sdd", "change.json"), {})
    items = change.get("items") or change.get("changes") or []
    unbooked = [i for i in items if not i.get("id") or not i.get("area")]
    results.append(("F1 变更记账", "PASS" if not unbooked else "FAIL",
                    f"{len(items)} 条变更，缺 id/area 的 {len(unbooked)} 条"))

    # F2 提案三件套
    props = sorted(glob.glob(os.path.join(repo, "proposals", "*")))
    incomplete = []
    for p in props:
        if not os.path.isdir(p):
            continue
        have = {f.lower() for f in os.listdir(p)}
        need = {"claim", "repro", "diff"}
        if not all(any(n in h for h in have) for n in need):
            incomplete.append(os.path.basename(p))
    results.append(("F2 提案三件套", "PASS" if not incomplete else "FAIL",
                    f"提案 {len(props)} 个，缺件 {len(incomplete)} 个" +
                    (f"（{', '.join(incomplete[:3])}）" if incomplete else "")))

    # F3 verified_by ≠ author
    bad_verifiers = []
    for p in props:
        meta = load_json(os.path.join(p, "meta.json"), {})
        if meta.get("status") in ("merged", "accepted"):
            a, v = meta.get("author"), meta.get("verified_by")
            if not v or v == a:
                bad_verifiers.append(os.path.basename(p))
    results.append(("F3 评审不同人", "PASS" if not bad_verifiers else "FAIL",
                    f"已合并 {sum(1 for p in props if load_json(os.path.join(p, 'meta.json'), {}).get('status') in ('merged','accepted'))} 个，" +
                    f"评审人缺失或自审 {len(bad_verifiers)} 个"))

    # F4 到期未判
    claims = load_jsonl(os.path.join(repo, ".sdd", "claims.jsonl"))
    overdue = [c for c in claims if c.get("status") == "pending" and c.get("expires_d") and
               c.get("expires_d") < "2026-12-10"]
    results.append(("F4 断言到期", "PASS" if not overdue else "WARN",
                    f"断言 {len(claims)} 条，到期未判 {len(overdue)} 条"))

    width = max(len(r[0]) for r in results)
    for name, level, detail in results:
        print(f"{name.ljust(width)}  {level.ljust(5)}  {detail}")
    worst = "FAIL" if any(r[1] == "FAIL" for r in results) else \
            ("WARN" if any(r[1] == "WARN" for r in results) else "PASS")
    print(f"\n总判定：{worst}")

    if args.json:
        json.dump([{"check": r[0], "level": r[1], "detail": r[2]} for r in results],
                  open(os.path.join(repo, ".sdd", "flow.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    return 1 if worst == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
