"""bench — 拿已知答案的样本测判据，出精确率/召回率。

没有这一步，前面说的"能报出环、孤岛、撞名"全是自述。
自述不可验，样本可验。

做法：每个案例是一小组假项目文件 + 一个"应当报出哪些 rule"的期望集合。
跑完统计 tp/fp/fn，按判据分开算，因为"整体精确率"会把简单判据的分数
平均给难判据，那是骗人。

    python bench.py            # 跑全部，出表
    python bench.py --rules cycle,island
    python bench.py --json     # 给机器读
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import judge  # noqa: E402

# ── 样本对 ──────────────────────────────────────────────────────
# (判据, 案例名, 文件字典, 期望报出的 rule 集合)
# 正样本：应当报出这条 rule
# 负样本：不应当报出这条 rule（其余 rule 报什么都不管，只比对本条）
CASES = [
    # cycle
    ("cycle", "cycle_yes",
     {"a.py": "import b\n", "b.py": "import a\n"}, {"cycle"}),
    ("cycle", "cycle_no_chain",
     {"a.py": "import b\n", "b.py": "import c\n", "c.py": "x = 1\n"}, set()),
    ("cycle", "cycle_no_self",
     {"a.py": "import a\n"}, {"cycle"}),

    # island
    ("island", "island_yes",
     {"entry.py": "def main():\n    pass\n\nif __name__ == '__main__':\n    main()\n",
      "orphan.py": "def helper():\n    return 1\n"}, {"island"}),
    ("island", "island_no_used",
     {"entry.py": "import used\n\nif __name__ == '__main__':\n    pass\n",
      "used.py": "def helper():\n    return 1\n"}, set()),
    ("island", "island_no_pkg",
     {"entry.py": "if __name__ == '__main__':\n    pass\n",
      "pkg/__init__.py": "x = 1\n"}, set()),

    # contract_dup
    ("contract_dup", "dup_yes",
     {"a.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    a: int = 0\n    b: int = 0\n"),
      "b.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    x: float = 0.0\n")},
     {"contract_dup"}),
    ("contract_dup", "dup_no_same",
     {"a.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    a: int = 0\n"),
      "b.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    a: int = 0\n")},
     set()),

    # fanout_outlier
    ("fanout_outlier", "fanout_yes",
     dict({"hub.py": "".join(f"import m{i}\n" for i in range(14))},
          **{f"m{i}.py": "x = 1\n" for i in range(14)},
          **{"entry.py": "if __name__ == '__main__':\n    pass\n"}),
     {"fanout_outlier"}),
    ("fanout_outlier", "fanout_no",
     {"a.py": "import b\n", "b.py": "import c\n", "c.py": "x = 1\n",
      "entry.py": "import a\n\nif __name__ == '__main__':\n    pass\n"},
     set()),

    # file_oversize
    ("file_oversize", "big_yes",
     {"big.py": "\n".join(f"x{i} = {i}" for i in range(900)) + "\n"},
     {"file_oversize"}),
    ("file_oversize", "big_no",
     {"small.py": "\n".join(f"x{i} = {i}" for i in range(100)) + "\n"},
     set()),

    # articulation
    ("articulation", "art_yes",
     {"left.py": "import bridge\n",
      "bridge.py": "x = 1\n",
      "right.py": "import bridge\n"},
     {"articulation"}),
    ("articulation", "art_no_star",
     {"entry.py": "import a\nimport b\n\nif __name__ == '__main__':\n    pass\n",
      "a.py": "x = 1\n", "b.py": "y = 2\n"},
     set()),

    # ── 边界负样本：这些都"看起来像"但不算，专门用来量误报 ──
    ("file_oversize", "big_edge_800",
     {"edge.py": "\n".join(f"x{i} = {i}" for i in range(800)) + "\n"},
     set()),
    ("contract_dup", "dup_same_fields_reordered",
     {"a.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    a: int = 0\n    b: int = 0\n"),
      "b.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    b: int = 0\n    a: int = 0\n")},
     set()),
    ("contract_dup", "dup_diff_names",
     {"a.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Res:\n    a: int = 0\n"),
      "b.py": ("from dataclasses import dataclass\n\n\n"
               "@dataclass\nclass Result:\n    x: int = 0\n")},
     set()),
    ("fanout_outlier", "fanout_seven",
     dict({"hub.py": "".join(f"import m{i}\n" for i in range(7))},
          **{f"m{i}.py": "x = 1\n" for i in range(7)},
          **{"entry.py": "if __name__ == '__main__':\n    pass\n"}),
     set()),
    ("island", "island_intra_pkg",
     {"entry.py": "import pkg.a\n\nif __name__ == '__main__':\n    pass\n",
      "pkg/__init__.py": "x = 1\n",
      "pkg/a.py": "import pkg.b\n",
      "pkg/b.py": "y = 2\n"},
     set()),
    ("cycle", "cycle_diamond",
     {"entry.py": "import a\n\nif __name__ == '__main__':\n    pass\n",
      "a.py": "import b\nimport c\n",
      "b.py": "import d\n",
      "c.py": "import d\n",
      "d.py": "z = 1\n"},
     set()),
]


def run_case(files):
    """把假项目写进临时目录，抽事实，判，返回报出的 rule 集合。"""
    tmp = tempfile.mkdtemp(prefix="bench_")
    try:
        for rel, src in files.items():
            p = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True) if os.path.dirname(p) else None
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
        out = os.path.join(tmp, "_facts.json")
        r = subprocess.run([sys.executable, os.path.join(HERE, "facts.py"),
                            "--base", tmp, "--out", out],
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            return None, f"facts 失败: {r.stderr[:200]}"
        with open(out, encoding="utf-8") as f:
            fct = json.load(f)
        findings = judge.run(fct)
        return {x["rule"] for x in findings}, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def bench(only=None):
    rows = []
    for rule, name, files, expect in CASES:
        if only and rule not in only:
            continue
        got, err = run_case(files)
        if got is None:
            rows.append({"rule": rule, "case": name, "expect": sorted(expect),
                         "got": [], "ok": False, "err": err})
            continue
        hit = got & expect
        miss = expect - got
        # 正样本：只问"这条 rule 报出来了吗"，别的 rule 报什么都与本条无关。
        # 负样本：只问"这条 rule 有没有被冤枉"。
        # 拿别的判据的输出给这一条记分，等于让它们互相背锅。
        if expect:
            ok = not miss
            fp = 0
        else:
            ok = rule not in got
            fp = 1 if rule in got else 0
        rows.append({
            "rule": rule, "case": name,
            "expect": sorted(expect), "got": sorted(got),
            "tp": len(hit), "fn": len(miss), "fp": fp, "ok": ok,
        })
    return rows


def score(rows):
    """按判据分开算：这个判据在正样本上抓没抓到、在负样本上有没有乱报。"""
    per = {}
    for r in rows:
        d = per.setdefault(r["rule"], {"pos": 0, "pos_hit": 0,
                                       "neg": 0, "neg_clean": 0})
        if r["expect"]:
            d["pos"] += 1
            d["pos_hit"] += 1 if not r["fn"] else 0
        else:
            d["neg"] += 1
            # 只看本条判据有没有被冤枉，别的判据在这份夹具上说什么不算它的账
            d["neg_clean"] += 1 if not r["fp"] else 0
    return per


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="bench")
    ap.add_argument("--rules")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    only = set(a.rules.split(",")) if a.rules else None

    t0 = time.time()
    rows = bench(only)
    per = score(rows)

    if a.json:
        print(json.dumps({"cases": rows, "per_rule": per,
                          "elapsed": round(time.time() - t0, 2)},
                         ensure_ascii=False, indent=2))
        return 0

    bad = [r for r in rows if not r["ok"]]
    print(f"跑 {len(rows)} 个案例，{len(bad)} 个不符合预期，{time.time()-t0:.1f}s\n")

    print(f"{'判据':<18}{'正样本':<10}{'负样本':<10}{'说明'}")
    print("-" * 66)
    for rule, d in per.items():
        p = f"{d['pos_hit']}/{d['pos']}" if d["pos"] else "-"
        n = f"{d['neg_clean']}/{d['neg']}" if d["neg"] else "-"
        note = ""
        if d["pos"] and d["pos_hit"] < d["pos"]:
            note += "漏报 "
        if d["neg"] and d["neg_clean"] < d["neg"]:
            note += "误报 "
        print(f"{rule:<18}{p:<10}{n:<10}{note or 'ok'}")

    if bad:
        print("\n不符合预期的案例：")
        for r in bad:
            print(f"  [{r['rule']}] {r['case']}: 期望 {r['expect']} 实得 {r['got']}")
            if r.get("err"):
                print(f"     {r['err']}")

    print("\n统计口径：")
    print("  正样本 = 应当报出这条 rule，抓到才算对（漏报 = 不可靠）")
    print("  负样本 = 不应当报出这条 rule，一条没报才算对（误报 = 噪声）")
    print("  本表不给总分。整体精确率会把简单判据的分平均给难判据。")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
