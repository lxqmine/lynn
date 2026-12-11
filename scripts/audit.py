#!/usr/bin/env python3
"""audit — 唯一入口。

为什么要把入口固定下来：

1. 抽事实（facts）、判定（judge）、报告（show）每一步都能单独跑，
   但"怎么跑"一旦有五种写法，结果就不再可比——换个 --base 的写法
   就换了一整套数字，而没人记得住上次是怎么写的。
2. 默认值写死在被检对象上：不带参数就是检本仓库自己。
   想让检查官检自己，命令必须短到不用回忆。
3. 口径不许临时改：排除项、判据集合、严重度都在这里一次性定死，
   别在下游脚本里各自加白名单。

约定：
- 退出码 0 = 跑完了（findings 非空也算跑完；findings 不是失败，是待裁定）
- 退出码 2 = 跑挂了（抽事实失败、判据抛异常）
- 默认排除 `_bad/`：那是 bench 的夹具，故意长成有问题的样子，
  拿它当被检对象只会得到"夹具确实坏了"这种废话。

用法:
  python scripts/audit.py                 # 检本仓库
  python scripts/audit.py --base PATH     # 检别处
  python scripts/audit.py --json          # 机器可读
  python scripts/audit.py --only cycle,island
  python scripts/audit.py --save-facts    # 顺手落 facts.json，便于复现
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import facts as F  # noqa: E402
import judge as J  # noqa: E402

# 夹具目录：故意长成有问题的样子，不作被检对象
FIXTURES = ("_bad", "_rt")


def _norm(p):
    """facts 里的 path 统一成 / 分隔，这里跟着 normalize，别拿 os.sep 去比。"""
    return p.replace("\\", "/")


def _drop_fixtures(f):
    """把夹具目录里的模块和边从事实上摘掉，而不是改判据。"""
    mods = f["modules"]
    keep = [m for m, x in mods.items()
            if not any(_norm(x["path"]).startswith(p + "/") for p in FIXTURES)]
    dropped = sorted(set(mods) - set(keep))
    f["modules"] = {m: mods[m] for m in keep}
    f["edges"] = [e for e in f["edges"]
                  if e["from"] in f["modules"] and e["to"] in f["modules"]]
    return dropped


def _flatten(f):
    """一个项目如果所有 .py 都在同一个顶层目录下，那它们被导入时用的是平铺名。

    这个仓库就是这种情况：脚本躺在 scripts/ 下，靠 sys.path.insert(0, HERE)
    互相 import，写的是 `import facts`。按 `scripts.facts` 建 id 会得到
    "0 条边"——图是空的，判据全部静默失效，而输出看起来还很正常。
    宁可显式地把前缀摘掉，并在报告里说出来。

    仅当所有模块路径的首段相同、且该目录本身不是包（没有 __init__.py）时才做。
    """
    mods = f["modules"]
    if not mods:
        return ""
    paths = [_norm(x["path"]) for x in mods.values()]
    prefix = paths[0].split("/")[0]
    if not all(p.startswith(prefix + "/") for p in paths):
        return ""
    if any(p == prefix + "/__init__.py" for p in paths):
        return ""
    ren = {m: (m[len(prefix) + 1:] if m.startswith(prefix + ".") else m)
           for m in mods}
    f["modules"] = {ren[m]: x for m, x in mods.items()}
    f["edges"] = [{**e, "from": ren.get(e["from"], e["from"]),
                   "to": ren.get(e["to"], e["to"])} for e in f["edges"]]
    return prefix


def _prefix(base):
    """算平铺前缀：所有 .py 同在一个非包顶层目录时，返回该目录名。

    返回 "" 表示不需要平铺。
    """
    paths = []
    for p in F._iter_py(base):
        rel = os.path.relpath(p, base).replace(os.sep, "/")
        if any(rel.startswith(x + "/") for x in FIXTURES):
            continue
        paths.append(rel)
    if not paths:
        return ""
    head = paths[0].split("/")[0]
    if not all(x.startswith(head + "/") for x in paths):
        return ""
    if any(x == head + "/__init__.py" for x in paths):
        return ""
    if head == "src":
        return ""  # _modname 已经处理过 src. 前缀
    return head


def audit(base, only=None, save_facts=False):
    prefix = _prefix(base)
    f = F.build(base, strip=prefix or None)
    dropped = _drop_fixtures(f)
    if save_facts:
        out = os.path.join(ROOT, "facts.json")
        with open(out, "w", encoding="utf-8") as fp:
            json.dump(f, fp, ensure_ascii=False, indent=1)
    findings = J.run(f, only=only)
    return f, findings, dropped, prefix


def concept_check():
    """本体体检：坐标齐不齐、失效条件写没写、实现与 judge 对不对得上。

    这一步跟扫项目无关，是检查"判据自己有没有归位"。
    放在同一个入口里，是因为口径要统一：概念没归位的判据不许单独报数。
    """
    try:
        import concepts as C
    except Exception as e:  # noqa: BLE001
        return [("concepts", f"引入失败：{e}")]
    return C.check()


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(prog="audit")
    ap.add_argument("--base", default=ROOT,
                    help="被检目录，默认本仓库根")
    ap.add_argument("--only", default=None, help="逗号分隔的判据名")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--save-facts", action="store_true")
    a = ap.parse_args()

    only = [s.strip() for s in a.only.split(",")] if a.only else None
    unknown = [s for s in (only or []) if s not in J.RULES]
    if unknown:
        print(f"未知判据: {unknown}；可用: {sorted(J.RULES)}")
        return 2

    base = os.path.abspath(a.base)
    try:
        f, findings, dropped, flat = audit(base, only=only,
                                           save_facts=a.save_facts)
    except Exception as e:
        print(f"audit 失败: {type(e).__name__}: {e}")
        return 2

    lines = sum(x["lines"] for x in f["modules"].values())
    cp = concept_check()
    if a.json:
        print(json.dumps({
            "base": base,
            "modules": len(f["modules"]),
            "lines": lines,
            "flattened_prefix": flat,
            "excluded_fixtures": dropped,
            "findings": findings,
            "concepts_problems": cp,
        }, ensure_ascii=False, indent=1))
        return 0 if not cp else 3

    print(f"=== audit  {base}")
    print(f"    {len(f['modules'])} 模块 / {lines} 行 / "
          f"{len(f['edges'])} 边" +
          (f"（已排除夹具 {len(dropped)} 个）" if dropped else "") +
          (f"（已平铺前缀 {flat}/）" if flat else ""))
    J.show(findings)
    if cp:
        print("本体体检：")
        for cid, msg in cp:
            print(f"  FAIL [{cid}] {msg}")
        print("  判据没归位时，上面这些 findings 的严重度不可信。")
        return 3
    print("本体体检：ok（概念 → 判据 → 事实 三层对得上）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
