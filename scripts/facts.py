#!/usr/bin/env python3
"""facts — 把代码抽成结构化事实，供判据使用。

为什么要这一层：正则只能回答"这个词出现过吗"，回答不了
"这个函数被谁调用"、"这个类和那个类是不是同一个东西的两份定义"。
先抽事实，判据才有东西可判。

刻意只做 Python，刻意不做类型推断。
事实错了比没有事实更糟——所以每一条都带 lineno，能回去看。

用法:
  python facts.py --base path/to/project --out facts.json
  python facts.py --base . --stats
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys

SKIP = {"__pycache__", ".git", ".venv", "venv", "env", "node_modules",
        "build", "dist", ".mypy_cache", ".pytest_cache", ".ruff_cache",
        "site-packages", ".idea", ".vscode"}
FACTS_VERSION = 1


def _iter_py(base):
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for f in sorted(files):
            if f.endswith(".py"):
                yield os.path.join(root, f)


def _modname(base, path):
    rel = os.path.relpath(path, base).replace(os.sep, "/")
    rel = rel[:-3] if rel.endswith(".py") else rel
    rel = rel.replace("/", ".")
    if rel.endswith(".__init__"):
        rel = rel[: -len(".__init__")]
    if rel.startswith("src."):
        rel = rel[4:]
    return rel


def _imports(tree):
    """返回 [{target, names, lineno, kind}]。

    kind 里区分 star 与 dynamic —— 这两类边不可靠，
    判据要么排除它们，要么单独统计，不能混进"依赖"里。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append({"target": a.name, "names": [], "lineno": node.lineno,
                            "kind": "absolute", "alias": a.asname or ""})
        elif isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            kind = "star" if names == ["*"] else ("relative" if node.level else "absolute")
            out.append({"target": node.module or "", "names": names,
                        "lineno": node.lineno, "kind": kind, "level": node.level})
        elif isinstance(node, ast.Call):
            f = node.func
            name = getattr(f, "attr", None) or getattr(f, "id", None)
            if name in ("import_module", "__import__"):
                out.append({"target": "", "names": [], "lineno": node.lineno,
                            "kind": "dynamic", "alias": ""})
    return out


def _defs(tree):
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append({"name": node.name, "kind": "function", "lineno": node.lineno,
                        "args": [a.arg for a in node.args.args],
                        "decorators": [_dname(d) for d in node.decorator_list]})
        elif isinstance(node, ast.ClassDef):
            fields = []
            bases = [_dname(b) for b in node.bases]
            for sub in node.body:
                if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                    fields.append(sub.target.id)
                elif isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        if isinstance(t, ast.Name):
                            fields.append(t.id)
            out.append({"name": node.name, "kind": "class", "lineno": node.lineno,
                        "bases": bases, "fields": fields,
                        "decorators": [_dname(d) for d in node.decorator_list]})
    return out


def _dname(node):
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def _calls(tree):
    """被调用名字的粗糙集合。不是调用图——只记"这个模块喊过谁"。

    这样做的理由：真调用图需要类型推断，成本远超收益；
    而"喊过这个名字"对判"孤岛"、"契约漂移"已经够用。
    """
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                names.add(f.id)
            elif isinstance(f, ast.Attribute):
                names.add(f.attr)
    return sorted(names)


def build(base, strip=None):
    """strip: 平铺前缀。

    有些项目所有 .py 都躺在一个非包目录里（scripts/），运行时靠
    sys.path.insert 互相 import，写的是 `import facts` 而不是
    `from scripts import facts`。不摘掉这层前缀，模块 id 是
    `scripts.facts`，边一条都解析不上——图是空的，判据全体静默失效，
    而报告看起来还很正常（"0 findings"）。宁可在入口显式声明。
    """
    mods, edges, errors = {}, [], []
    for path in _iter_py(base):
        mid = _modname(base, path)
        if strip and mid.startswith(strip + "."):
            mid = mid[len(strip) + 1:]
        try:
            src = open(path, encoding="utf-8").read()
            tree = ast.parse(src)
        except (OSError, SyntaxError, UnicodeDecodeError) as e:
            errors.append({"module": mid, "error": f"{type(e).__name__}: {e}"})
            continue
        imps = _imports(tree)
        mods[mid] = {
            "id": mid,
            "path": os.path.relpath(path, base).replace(os.sep, "/"),
            "lines": src.count("\n") + (0 if src.endswith("\n") else 1),
            "imports": imps,
            "defs": _defs(tree),
            "calls": _calls(tree),
            "has_main_guard": "__name__" in src and "__main__" in src,
        }
        for im in imps:
            if im["kind"] in ("dynamic", "star"):
                continue
            tgt = _resolve(im["target"], mid, im.get("level", 0), list(mods))
            if tgt:
                edges.append({"from": mid, "to": tgt, "lineno": im["lineno"],
                              "kind": im["kind"]})
    # 二次解析：先收集完模块名再补边（否则跨包引用会漏）
    edges = []
    for mid, m in mods.items():
        for im in m["imports"]:
            if im["kind"] in ("dynamic", "star"):
                continue
            cands = []
            if im["kind"] == "relative":
                # 包的 __init__.py 里，`from .features import x` 的基准是包自己，
                # 不是上一层。按"模块名去掉最后一段"算会把基准抬高一层，
                # 于是所有包内相对导入都解析不到——包内模块全被判孤岛。
                parts = mid.split(".")
                if str(m.get("path", "")).endswith("__init__.py"):
                    base_pkg = parts
                else:
                    base_pkg = parts[: max(0, len(parts) - 1)]
                lvl = max(0, im.get("level", 1) - 1)
                prefix = ".".join(base_pkg[: len(base_pkg) - lvl]) if lvl else ".".join(base_pkg)
                if im["target"]:
                    cands.append(f"{prefix}.{im['target']}" if prefix else im["target"])
                for n in im["names"]:
                    cands.append(f"{prefix}.{n}" if prefix else n)
            else:
                cands.append(im["target"])
                for n in im["names"]:
                    cands.append(f"{im['target']}.{n}" if im["target"] else n)
            tgt = None
            # 精确匹配优先，其次最长前缀。
            # 反过来会把所有子模块都吸到包名上（扇入全挂在 mvf 上），
            # 那样画出来的图是假的，比没有图更坏。
            for c in cands:
                if c in mods:
                    tgt = c
                    break
            if tgt is None:
                for k in sorted(mods, key=len, reverse=True):
                    hit = False
                    for c in cands:
                        if c.startswith(k + ".") or k.startswith(c + "."):
                            tgt = k
                            hit = True
                            break
                    if hit:
                        break
            # 自环必须留下：`import a` 写在 a.py 里就是自环，
            # 丢掉它 ring 判据永远看不见"这个模块 import 了自己"。
            if tgt:
                edges.append({"from": mid, "to": tgt, "lineno": im["lineno"],
                              "kind": im["kind"]})
    return {"facts_version": FACTS_VERSION, "base": os.path.abspath(base),
            "modules": mods, "edges": edges, "errors": errors}


def _resolve(target, mid, level, known):
    return None


def stats(f):
    m, e = f["modules"], f["edges"]
    lines = sum(x["lines"] for x in m.values())
    deg_in, deg_out = {}, {}
    for ed in e:
        deg_out[ed["from"]] = deg_out.get(ed["from"], 0) + 1
        deg_in[ed["to"]] = deg_in.get(ed["to"], 0) + 1
    print(f"模块 {len(m)}  行 {lines}  边 {len(e)}  解析失败 {len(f['errors'])}")
    if f["errors"]:
        for er in f["errors"]:
            print(f"  parse-fail {er['module']}: {er['error']}")
    print("扇出 top:", ", ".join(f"{k}({v})" for k, v in
                              sorted(deg_out.items(), key=lambda x: -x[1])[:6]))
    print("扇入 top:", ", ".join(f"{k}({v})" for k, v in
                              sorted(deg_in.items(), key=lambda x: -x[1])[:6]))
    dyn = sum(1 for x in m.values() for i in x["imports"] if i["kind"] == "dynamic")
    star = sum(1 for x in m.values() for i in x["imports"] if i["kind"] == "star")
    print(f"不可靠边来源: dynamic {dyn}, star {star}（这两类无法解析，判据应单列）")
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="facts")
    ap.add_argument("--base", default=".")
    ap.add_argument("--out", metavar="FILE")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()
    f = build(a.base)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fp:
            json.dump(f, fp, ensure_ascii=False, indent=1)
        print(f"wrote {a.out}: {len(f['modules'])} 模块 / {len(f['edges'])} 边")
    if a.stats or not a.out:
        return stats(f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
