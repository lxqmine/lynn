#!/usr/bin/env python3
"""tools/scan.py — 抽边（由 scripts/edges.py 演进，新增 --manual 与 --level）。

用法：
  python tools/scan.py --base F:/workspace/syne2 --out out/edges.json --stats
  python tools/scan.py --base . --out out/edges.json --manual manual/edges.tsv

输出：
  {"base":..., "edges":[{from,to,kind,view,evidence,note,precision,scope,hits}],
   "blind_spots":[{file,line,reason}], "by_kind":{}, "by_view":{}, "by_scope":{}}

原则：
  1) 每条边必须带 evidence（文件:行 或 "file:import 语句"），否则不建边。
  2) 抽不到的不许猜 —— 记 blind_spots。
  3) 第三方包折叠成 external:<name>，不展开。
"""
import argparse
import ast
import json
import os
import re
import sys
from collections import Counter

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
             ".next", "out", ".tmp", ".pytest_cache", "site-packages", "vendor"}
PY_EXT = (".py",)
JS_EXT = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")

KIND_VIEW = {
    "py_import": "space", "py_from_import": "space", "py_dynamic_import": "space",
    "js_import": "space", "js_require": "space", "js_dynamic_import": "space",
    "http_call": "space", "db_table_read": "space", "db_table_write": "space",
    "file_path": "space",
    "env_read": "ops", "py_subprocess": "ops",
    "declares": "env", "installed": "env",
    "migration_order": "time", "cron_before": "time",
    "change_touches": "evo", "refactor_merges": "evo", "claim_verdict": "evo",
    "serves": "cross", "schedules": "cross", "reads": "cross", "records": "cross",
}

SQL_TABLE = re.compile(r"\b(?:from|join|into|update|table)\s+(?:if\s+not\s+exists\s+)?([a-z_]+\.[a-z_]+)\b", re.I)
URL = re.compile(r"https?://([A-Za-z0-9_.\-]+)")
ENV_PY = re.compile(r"os\.environ(?:\.get)?[\[(]\s*[\"']([A-Z0-9_]{3,})[\"']")
ENV_JS = re.compile(r"process\.env\.([A-Z0-9_]{3,})")
PATH_CONST = re.compile(r"[\"']((?:[A-Za-z]:[\\/]|\.{1,2}/|/)[^\"'\n]{3,})[\"']")
FETCH = re.compile(r"fetch\(\s*[\"'`]([^\"'`]+)[\"'`]")
SUBPROC = ("run", "Popen", "call", "check_call", "check_output", "system")


STDLIB = set("""
__future__ abc argparse asyncio base64 bisect calendar collections concurrent contextlib
copy csv dataclasses datetime decimal difflib email enum fnmatch fractions functools gc getpass
glob gzip hashlib heapq hmac html http importlib inspect io ipaddress itertools json logging
lzma math mimetypes multiprocessing numbers operator os pathlib pickle pprint queue random re
secrets shutil signal socket sqlite3 ssl stat statistics string struct subprocess sys tarfile
tempfile textwrap threading time timeit traceback types typing unicodedata unittest urllib uuid
warnings weakref xml zipfile zlib
""".split())


THIRD_PARTY = set("""
react next vue svelte solid-js lightweight-charts fastapi pydantic asyncpg akshare numpy
pandas uvicorn httpx requests starlette pytest yaml tqdm orjson
""".split())


def ext(head):
    """裸模块名 → external 节点；仓内模块返回 None。"""
    if head in STDLIB:
        return "external:stdlib:" + head
    if head in THIRD_PARTY:
        return "external:" + head
    return None


def external_of(dst, kind):
    """判是否外部依赖。"""
    if kind in ("db_table_read", "db_table_write", "env_read", "http_call", "migration_order"):
        return None
    if dst.startswith("@") or dst.startswith("/"):
        return "external:" + dst
    head = dst.split("/")[0]
    return ext(head)


def rel(base, p):
    return os.path.relpath(p, base).replace(os.sep, "/")


def modid(base, p):
    r = rel(base, p)
    for ext in PY_EXT + JS_EXT:
        if r.endswith(ext):
            r = r[: -len(ext)]
            break
    if r.endswith("/__init__") or r.endswith("/index"):
        r = r.rsplit("/", 1)[0]
    # base 是子目录时 rel 会带 ../，标准化掉
    while r.startswith("../"):
        r = r[3:]
    return r


def add(edges, src, dst, kind, evidence, note="", precision="A", scope="internal", hits=1):
    if src == dst:  # 包导入自己（from app.api import extra）不是环
        return
    edges.append({"from": src, "to": dst, "kind": kind,
                  "view": KIND_VIEW.get(kind, "space"),
                  "evidence": evidence, "note": note,
                  "precision": precision, "scope": scope, "hits": hits})


MANIFEST_DEP = re.compile(r'"([a-z0-9@/._-]+)"\s*:\s*"([~^]?[0-9][^"]*)"')


def scan_manifest(base, path, edges, blind):
    """env 视角：依赖清单声明 → declares（manifest:<path> → dep:<name>@<ver>）。"""
    r = rel(base, path)
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except Exception:
        return
    key = "manifest:" + r
    if path.endswith("package.json"):
        for i, line in enumerate(text.splitlines(), 1):
            for m in MANIFEST_DEP.finditer(line):
                name, ver = m.group(1), m.group(2)
                if name.startswith("$"):
                    continue
                add(edges, key, "dep:%s@%s" % (name, ver), "declares",
                    "%s:%d" % (r, i), precision="A", scope="external")
    elif path.endswith("requirements.txt"):
        for i, line in enumerate(text.splitlines(), 1):
            t = line.strip()
            if not t or t.startswith("#"):
                continue
            m = re.match(r"([A-Za-z0-9_.\-]+)\s*(?:==|>=|~=)?\s*([0-9][^\s#]*)", t)
            if m:
                add(edges, key, "dep:%s@%s" % (m.group(1), m.group(2)), "declares",
                    "%s:%d" % (r, i), precision="A", scope="external")


def scan_python(base, path, edges, blind):
    text = open(path, encoding="utf-8", errors="replace").read()
    src = modid(base, path)
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        blind.append({"file": rel(base, path), "line": e.lineno or 0, "reason": "syntax_error"})
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                dst = ext(a.name.split("/")[0]) or a.name.replace(".", "/")
                add(edges, src, dst, "py_import",
                    f"{rel(base, path)}:{node.lineno}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                blind.append({"file": rel(base, path), "line": node.lineno, "reason": "relative_import"})
                continue
            if not node.module:
                continue
            pkg = node.module.replace(".", "/")
            dst = ext(pkg.split("/")[0]) or pkg
            if dst == pkg:  # 仓内：优先指到被导入的子模块，而不是包
                for a in node.names:
                    sub = pkg + "/" + a.name
                    if os.path.exists(os.path.join(base, sub + ".py")):
                        add(edges, src, sub, "py_from_import", f"{rel(base, path)}:{node.lineno}")
                        break
                else:
                    add(edges, src, dst, "py_from_import", f"{rel(base, path)}:{node.lineno}")
            else:
                add(edges, src, dst, "py_from_import", f"{rel(base, path)}:{node.lineno}")
        elif isinstance(node, ast.Call):
            fn = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if fn == "import_module" and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                add(edges, src, modid(base, node.args[0].value.replace(".", "/")),
                    "py_dynamic_import", f"{rel(base, path)}:{node.lineno}", precision="B")
            elif fn in SUBPROC and node.args:
                first = node.args[0]
                argv = None
                if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
                    first = first.elts[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    argv = first.value
                elif isinstance(first, ast.Attribute) and first.attr == "executable":
                    # sys.executable 在运行期是确定的解释器路径，等价于字面量 "python"。
                    # 认它不算放宽：它不是反射，也不会在两次运行间指到不同的东西。
                    argv = "python"
                if argv:
                    add(edges, src, "cmd:" + argv.split()[0], "py_subprocess",
                        f"{rel(base, path)}:{node.lineno}", precision="B", scope="external")
                else:
                    blind.append({"file": rel(base, path), "line": node.lineno,
                                  "reason": "subprocess_arg_not_literal"})
            elif fn in ("getattr", "eval", "exec"):
                blind.append({"file": rel(base, path), "line": node.lineno, "reason": f"dynamic_{fn}"})
    for i, line in enumerate(text.splitlines(), 1):
        # 排除 python 的 from/import 行，否则 `from app.core import x` 会被 SQL 正则误判成表 app.core
        py_import_line = re.match(r"\s*(from\s+\S+\s+import|import\s+\S+)", line)
        for m in SQL_TABLE.finditer(line):
            if py_import_line:
                continue
            kind = "db_table_write" if re.search(r"\b(insert|update|delete|create|alter)\b", line, re.I) else "db_table_read"
            add(edges, src, "db:" + m.group(1).lower(), kind, f"{rel(base, path)}:{i}", precision="B", scope="internal")
        for m in ENV_PY.finditer(line):
            add(edges, src, "env:" + m.group(1), "env_read", f"{rel(base, path)}:{i}", precision="B", scope="internal")
        for m in PATH_CONST.finditer(line):
            v = m.group(1)
            if "://" in v:
                continue
            add(edges, src, "fs:" + v.replace("\\", "/")[:80], "file_path",
                f"{rel(base, path)}:{i}", precision="B", scope="internal")


def scan_js(base, path, edges, blind):
    text = open(path, encoding="utf-8", errors="replace").read()
    src = modid(base, path)
    r = rel(base, path)
    for i, line in enumerate(text.splitlines(), 1):
        for m in re.finditer(r"\bimport\s+[^;'\"]*?from\s*[\"']([^\"']+)[\"']", line):
            dst = m.group(1)
            add(edges, src, external_of(dst, "js_import") or dst, "js_import", f"{r}:{i}",
                scope="external" if external_of(dst, "js_import") else "internal")
        for m in re.finditer(r"\brequire\(\s*[\"']([^\"']+)[\"']\s*\)", line):
            dst = m.group(1)
            add(edges, src, external_of(dst, "js_require") or dst, "js_require", f"{r}:{i}",
                scope="external" if external_of(dst, "js_require") else "internal")
        for m in re.finditer(r"\bimport\(\s*[\"']([^\"']+)[\"']\s*\)", line):
            dst = m.group(1)
            add(edges, src, external_of(dst, "js_dynamic_import") or dst, "js_dynamic_import",
                f"{r}:{i}", precision="B",
                scope="external" if external_of(dst, "js_dynamic_import") else "internal")
        for m in FETCH.finditer(line):
            u = m.group(1)
            if u.startswith("/"):
                add(edges, src, "endpoint:" + u, "http_call", f"{r}:{i}",
                    note="same_origin_path", precision="B", scope="internal")
            else:
                mm = URL.search(u)
                add(edges, src, "ext:" + (mm.group(1) if mm else u), "http_call", f"{r}:{i}",
                    precision="B", scope="external")
        for m in ENV_JS.finditer(line):
            add(edges, src, "env:" + m.group(1), "env_read", f"{r}:{i}", precision="B", scope="internal")


def scan_time_evo(base, edges, blind):
    mig = os.path.join(base, "server", "migrations")
    if os.path.isdir(mig):
        files = sorted(f for f in os.listdir(mig) if f.endswith(".sql"))
        for a, b in zip(files, files[1:]):
            add(edges, "migration:" + a, "migration:" + b, "migration_order",
                f"server/migrations/{a} → {b}", scope="internal")
    change = os.path.join(base, ".sdd", "change.json")
    if os.path.exists(change):
        try:
            data = json.load(open(change, encoding="utf-8"))
        except Exception:
            data = {}
        items = data.get("items") or data.get("changes") or []
        for it in items:
            area = it.get("area")
            if not area:
                continue
            cid = it.get("id", "?")
            add(edges, "change:" + cid, "area:" + area, "change_touches",
                f".sdd/change.json#{cid}", note=it.get("layer", ""), scope="internal")
            tgt = it.get("merged_into")
            if tgt:
                add(edges, "change:" + cid, "change:" + tgt, "refactor_merges",
                    f".sdd/change.json#{cid}", scope="internal")


def load_manual(base, path, edges):
    if not path or not os.path.exists(path):
        return 0
    n = 0
    for i, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        f, t, k, ev = parts[:4]
        add(edges, f, t, k, ev, precision="manual", scope="cross")
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manual", default=None)
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()

    base = os.path.abspath(args.base)
    edges, blind = [], []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            p = os.path.join(root, fn)
            if fn.endswith(PY_EXT):
                scan_python(base, p, edges, blind)
            elif fn.endswith(JS_EXT):
                scan_js(base, p, edges, blind)
            elif fn in ("package.json", "requirements.txt"):
                scan_manifest(base, p, edges, blind)

    scan_time_evo(base, edges, blind)
    manual_n = load_manual(base, args.manual, edges)

    # 聚合重复边（env_read/http_call 等同一变量逐行重复）
    agg = {}
    for e in edges:
        k = (e["from"], e["to"], e["kind"])
        if k in agg:
            agg[k]["hits"] += 1
        else:
            agg[k] = dict(e)
    edges = list(agg.values())

    by_kind = Counter(e["kind"] for e in edges)
    by_view = Counter(e["view"] for e in edges)
    by_scope = Counter(e["scope"] for e in edges)

    # 盲点按"代码位置"去重，不按出现次数。
    # 同一行的两个 getattr 是同一个盲点：不修这一行，改两遍还是盲的。
    # 反过来，按次数计会把"一行写了两处反射"算成两个问题，让比例虚高，
    # 而分母（边）是按 import 语句算的 —— 单位不一致，M1 就没法比。
    seen, uniq = set(), []
    for b in blind:
        k = (b["file"], b["line"], b["reason"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    dup = len(blind) - len(uniq)
    blind = uniq

    out = {"base": base, "edges": edges, "blind_spots": blind,
           "by_kind": dict(by_kind), "by_view": dict(by_view), "by_scope": dict(by_scope),
           "counts": {"edges": len(edges), "blind": len(blind), "manual": manual_n,
                      "blind_dedup_dropped": dup}}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    if args.stats:
        print(f"边 {len(edges)} 条，盲点 {len(blind)} 处，人工边 {manual_n} 条")
        print("按视角：" + "，".join(f"{k} {v}" for k, v in by_view.most_common()))
        print("按 kind：" + "，".join(f"{k} {v}" for k, v in by_kind.most_common(10)))
        print("按 scope：" + "，".join(f"{k} {v}" for k, v in by_scope.most_common()))
        print("盲点比例：%.1f%%" % (100.0 * len(blind) / max(1, len(edges) + len(blind))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
