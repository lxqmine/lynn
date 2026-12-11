#!/usr/bin/env python3
"""edges — 多视角、多 kind 的结构边抽取。

和 facts.py 的区别：
  facts.py   只做 Python，只抽 import，边没有 kind 也没有视角
  edges.py   多语言（py/js/ts）、多 kind（静态/动态/子进程/HTTP/DB/环境变量/文件路径），
             每条边带 view（五个基本视角之一）与 evidence（file:line）

设计原则（对应 docs/VIEWS.md 第 7 节）：
  - 只建"有证据"的边；参数是变量时不猜，进 blind_spots
  - 每条边都能回到 file:line
  - 输出按 kind × view 分组，方便判据按视角取子图

用法:
  python edges.py --base F:/workspace/syne2 --out .tmp/edges.json
  python edges.py --base . --stats
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys

SKIP = {"__pycache__", ".git", ".venv", "venv", "env", "node_modules", "build", "dist",
        ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages", ".idea", ".vscode",
        ".next", "out", "vendor", ".tmp", "traces", "_rt", "_bad"}

# 视角常量
SPACE, TIME, OPS, ENV, EVO = "space", "time", "ops", "env", "evo"

# kind -> view
KIND_VIEW = {
    "py_import": SPACE, "py_from_import": SPACE, "py_dynamic_import": SPACE,
    "py_subprocess": SPACE, "string_entry": SPACE,
    "js_import": SPACE, "js_require": SPACE, "js_dynamic_import": SPACE,
    "migration_order": TIME, "lifecycle_hold": TIME, "cron_before": TIME, "claim_expiry": TIME,
    "env_read": OPS, "config_read": OPS, "constant_dup": OPS, "override": OPS,
    "http_call": ENV, "db_table_read": ENV, "db_table_write": ENV,
    "file_path": ENV, "credential_ref": ENV, "gateway": ENV,
    "change_touches": EVO, "refactor_merges": EVO, "recurrence": EVO, "claim_verdict": EVO,
}

SQL_TABLE = re.compile(
    r"\b(?:from|join|into|update|table)\s+([a-z_][a-z0-9_]*\.?[a-z_][a-z0-9_]*)", re.I)
URL = re.compile(r"https?://([a-zA-Z0-9_.\-]+)")
PATH_CONST = re.compile(r"""['"]([A-Za-z]:[\\/][^'"]{3,}|/(?:f|home|var|tmp)/[^'"]{3,})['"]""")
ENV_READ = re.compile(r"""(?:os\.environ(?:\.get)?\s*[\(\[]\s*['"]([A-Z0-9_]{3,})|process\.env\.([A-Z0-9_]{3,})|getenv\(\s*['"]([A-Z0-9_]{3,}))""")


def _iter(base, exts):
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for f in sorted(files):
            if f.endswith(exts):
                yield os.path.join(root, f)


def _rel(base, path):
    return os.path.relpath(path, base).replace(os.sep, "/")


def _modname(base, path):
    rel = _rel(base, path)
    mod = rel[:-3] if rel.endswith((".py",)) else rel
    mod = mod.replace("/", ".")
    if mod.endswith(".__init__"):
        mod = mod[: -len(".__init__")]
    return mod


def _add(edges, src, dst, kind, file, line, note=""):
    view = KIND_VIEW.get(kind, "unknown")
    edges.append({"from": src, "to": dst, "kind": kind, "view": view,
                  "evidence": f"{file}:{line}", "note": note})


def scan_python(base, f, edges, blind):
    rel = _rel(base, f)
    try:
        src = open(f, encoding="utf-8", errors="replace").read()
        tree = ast.parse(src)
    except (SyntaxError, ValueError) as e:
        blind.append({"file": rel, "why": f"parse_error: {e}"})
        return
    me = _modname(base, f)
    for node in ast.walk(tree):
        # 静态 import / from-import
        if isinstance(node, ast.Import):
            for a in node.names:
                _add(edges, me, a.name, "py_import", rel, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                blind.append({"file": rel, "line": node.lineno,
                              "why": "relative_import（未解析包根）"})
                continue
            if node.module:
                _add(edges, me, node.module, "py_from_import", rel, node.lineno)
        # 动态 import：只认字符串字面量
        elif isinstance(node, ast.Call):
            name = ""
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            if name in {"import_module", "__import__"}:
                arg = node.args[0] if node.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    _add(edges, me, arg.value, "py_dynamic_import", rel, node.lineno)
                else:
                    blind.append({"file": rel, "line": node.lineno,
                                  "why": "dynamic_import 参数是变量"})
            if name in {"run", "Popen", "call", "check_output", "system"}:
                arg = node.args[0] if node.args else None
                lit = None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    lit = arg.value
                elif isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
                    first = arg.elts[0]
                    if isinstance(first, ast.Constant) and isinstance(first.value, str):
                        lit = first.value
                if lit:
                    _add(edges, me, lit, "py_subprocess", rel, node.lineno)
                else:
                    blind.append({"file": rel, "line": node.lineno,
                                  "why": "subprocess 参数非字面量"})
            if name in {"getattr", "eval", "exec"}:
                blind.append({"file": rel, "line": node.lineno,
                              "why": f"{name} 动态入口，不建边"})
    # 文本类边：SQL 表、URL、路径、环境变量
    for i, line in enumerate(src.splitlines(), 1):
        for m in SQL_TABLE.finditer(line):
            tbl = m.group(1)
            if "." in tbl:
                kind = "db_table_write" if re.search(r"\b(insert into|update|delete from)\b", line, re.I) else "db_table_read"
                _add(edges, me, tbl, kind, rel, i)
        for m in URL.finditer(line):
            _add(edges, me, m.group(1), "http_call", rel, i)
        for m in PATH_CONST.finditer(line):
            _add(edges, me, m.group(1), "file_path", rel, i)
        for m in ENV_READ.finditer(line):
            key = m.group(1) or m.group(2) or m.group(3)
            if key:
                _add(edges, me, key, "env_read", rel, i)


JS_IMPORT = re.compile(r"""(?:^|\n)\s*import\s+(?:[^'"]+from\s+)?['"]([^'"]+)['"]""")
JS_REQUIRE = re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)""")
JS_DYN = re.compile(r"""import\(\s*['"]([^'"]+)['"]\s*\)""")


def scan_js(base, f, edges, blind):
    rel = _rel(base, f)
    try:
        src = open(f, encoding="utf-8", errors="replace").read()
    except OSError as e:
        blind.append({"file": rel, "why": f"read_error: {e}"})
        return
    me = _rel(base, f)
    for rx, kind in ((JS_IMPORT, "js_import"), (JS_REQUIRE, "js_require"), (JS_DYN, "js_dynamic_import")):
        for m in rx.finditer(src):
            line = src[: m.start()].count("\n") + 1
            _add(edges, me, m.group(1), kind, rel, line)
    for i, line in enumerate(src.splitlines(), 1):
        for m in URL.finditer(line):
            _add(edges, me, m.group(1), "http_call", rel, i)
        for m in ENV_READ.finditer(line):
            key = m.group(1) or m.group(2) or m.group(3)
            if key:
                _add(edges, me, key, "env_read", rel, i)
    # 前端 fetch 到后端路由：抽路径常量
    for i, line in enumerate(src.splitlines(), 1):
        for m in re.finditer(r"""fetch\(\s*[`'"]([/][^`'"]+)[`'"]""", line):
            _add(edges, me, m.group(1), "http_call", rel, i, note="same_origin_path")


def _is_external(dst: str) -> bool:
    """裸包名 / 带 @ 的都算外部；`/` 开头是前端同源路由，算外部 endpoints。"""
    if dst.startswith("@") or dst.startswith("/"):
        return True
    head = dst.split(".")[0]
    return head in {
        "os", "sys", "re", "json", "ast", "time", "datetime", "pathlib", "typing",
        "argparse", "subprocess", "collections", "itertools", "functools", "math",
        "asyncio", "asyncpg", "pydantic", "fastapi", "starlette", "uvicorn", "numpy",
        "pandas", "requests", "httpx", "yaml", "dotenv", "logging", "hashlib", "uuid",
        "react", "react-dom", "next", "lightweight-charts", "clsx", "ws", "node",
    } or head.startswith("dsh") or head.startswith("cordis")


def scan_time_evo(base, edges, blind):
    """时间视角与演化视角：文件系统与账本里的边。"""
    # time: 迁移顺序（序号是边：m_n -> m_{n+1}）
    mig_dir = os.path.join(base, "server", "migrations")
    if os.path.isdir(mig_dir):
        nums = sorted(int(m.group(1)) for f in os.listdir(mig_dir)
                      if (m := re.match(r"(\d+)", f)) and f.endswith(".sql"))
        for a, b in zip(nums, nums[1:]):
            edges.append({"from": f"migration.{a:03d}", "to": f"migration.{b:03d}",
                          "kind": "migration_order", "view": TIME,
                          "evidence": f"server/migrations/{a:03d}_*.sql", "note": ""})
    # time: cron 同一天内的先后（取自 .sdd/cron.json，若存在）
    cron = os.path.join(base, ".sdd", "cron.json")
    if os.path.isfile(cron):
        try:
            data = json.load(open(cron, encoding="utf-8"))
            jobs = sorted(data if isinstance(data, list) else data.get("jobs", []),
                          key=lambda j: j.get("at", ""))
            for a, b in zip(jobs, jobs[1:]):
                edges.append({"from": f"cron:{a.get('id')}", "to": f"cron:{b.get('id')}",
                              "kind": "cron_before", "view": TIME,
                              "evidence": ".sdd/cron.json", "note": ""})
        except (json.JSONDecodeError, OSError) as e:
            blind.append({"file": ".sdd/cron.json", "why": f"cron_parse: {e}"})
    # evo: 变更 -> 触碰的 area；补丁 -> 归并它的重构
    change = os.path.join(base, ".sdd", "change.json")
    if os.path.isfile(change):
        try:
            data = json.load(open(change, encoding="utf-8"))
            if isinstance(data, list):
                arr = data
            else:
                arr = data.get("items") or data.get("changes") or []
            for c in arr:
                cid = c.get("id", "?")
                area = c.get("area") or c.get("scope") or "unlabeled"
                edges.append({"from": f"change:{cid}", "to": f"area:{area}",
                              "kind": "change_touches", "view": EVO,
                              "evidence": ".sdd/change.json", "note": c.get("layer", "")})
                if c.get("merged_into"):
                    edges.append({"from": f"change:{cid}", "to": f"change:{c['merged_into']}",
                                  "kind": "refactor_merges", "view": EVO,
                                  "evidence": ".sdd/change.json", "note": ""})
        except (json.JSONDecodeError, OSError) as e:
            blind.append({"file": ".sdd/change.json", "why": f"change_parse: {e}"})
    # evo: 经验条目 / 断言账本（若在仓库里落成 jsonl）
    for rel in (".sdd/claims.jsonl", "kb/rules.jsonl"):
        p = os.path.join(base, rel)
        if os.path.isfile(p):
            for i, line in enumerate(open(p, encoding="utf-8", errors="replace"), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    blind.append({"file": rel, "line": i, "why": "jsonl 行解析失败"})
                    continue
                key = obj.get("id") or f"{rel}:{i}"
                verdict = obj.get("outcome") or obj.get("verdict") or "unknown"
                edges.append({"from": f"claim:{key}", "to": f"verdict:{verdict}",
                              "kind": "claim_verdict", "view": EVO,
                              "evidence": f"{rel}:{i}", "note": ""})


def dedupe(edges):
    seen, out = set(), []
    for e in edges:
        k = (e["from"], e["to"], e["kind"], e["evidence"])
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=".")
    ap.add_argument("--out", default="")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--view", default="")
    args = ap.parse_args(argv)

    base = os.path.abspath(args.base)
    edges, blind = [], []
    for f in _iter(base, (".py",)):
        scan_python(base, f, edges, blind)
    for f in _iter(base, (".js", ".jsx", ".ts", ".tsx", ".mjs")):
        scan_js(base, f, edges, blind)
    scan_time_evo(base, edges, blind)
    edges = dedupe(edges)

    # env/http/db 按 (from, to, kind) 聚合——逐行建边会把同一变量放大成几千条
    agg, keep = {}, []
    for e in edges:
        if e["kind"] in {"env_read", "http_call", "db_table_read", "db_table_write"}:
            k = (e["from"], e["to"], e["kind"])
            if k in agg:
                agg[k]["hits"] = agg[k].get("hits", 1) + 1
                continue
            e["hits"] = 1
            agg[k] = e
        keep.append(e)
    edges = keep
    for e in edges:
        e["scope"] = "external" if _is_external(e["to"]) else "internal"

    by_kind, by_view = {}, {}
    for e in edges:
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + 1
        by_view[e["view"]] = by_view.get(e["view"], 0) + 1

    result = {"base": base, "edges": edges, "blind_spots": blind,
              "by_kind": by_kind, "by_view": by_view,
              "counts": {"edges": len(edges), "blind": len(blind)}}

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fp:
            json.dump(result, fp, ensure_ascii=False, indent=1)

    if args.stats or not args.out:
        print(f"边 {len(edges)} 条，盲点 {len(blind)} 处")
        print("按视角：" + "，".join(f"{k} {v}" for k, v in sorted(by_view.items(), key=lambda x: -x[1])))
        print("按 kind：" + "，".join(f"{k} {v}" for k, v in sorted(by_kind.items(), key=lambda x: -x[1])))
        by_scope = {}
        for e in edges:
            by_scope[e.get("scope", "?")] = by_scope.get(e.get("scope", "?"), 0) + 1
        print("按 scope：" + "，".join(f"{k} {v}" for k, v in sorted(by_scope.items(), key=lambda x: -x[1])))
        if args.view:
            sub = [e for e in edges if e["view"] == args.view]
            print(f"\n--- 视角 {args.view} 的边（{len(sub)} 条）")
            for e in sub[:40]:
                print(f"  {e['from']} -[{e['kind']}]-> {e['to']}   {e['evidence']}")
        if blind:
            print(f"\n盲点前 10：")
            for b in blind[:10]:
                print(f"  {b.get('file')}:{b.get('line','-')}  {b['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
