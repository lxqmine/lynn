#!/usr/bin/env bash
# tools/build.sh — 一条命令跑完：抽边 → 两张图 → 两个检查。
#
# 用法：
#   bash tools/build.sh F:/workspace/syne2          # 目标仓
#   bash tools/build.sh F:/workspace/syne2/server server   # 只扫子目录
#
# 注意：本仓 ACL 拒绝低完整性进程建目录，`out/` 可能写不进去。
# 所以默认输出到目标仓的 .tmp/ae/ 下；需要落到本仓 out/ 时显式给 AE_OUT。

set -u
TARGET="${1:-F:/workspace/syne2}"
SUB="${2:-server}"
OUT="${AE_OUT:-$TARGET/.tmp/ae}"
PY="${PYTHON:-python}"

mkdir -p "$OUT" 2>/dev/null || true
export PYTHONIOENCODING=utf-8

echo "== 1/4 抽边 =="
"$PY" tools/scan.py --base "$TARGET/$SUB" --out "$OUT/edges.json" --stats || exit 1

echo
echo "== 2/4 静态图（internal） =="
"$PY" tools/render_static.py --edges "$OUT/edges.json" --out "$OUT/static" --focus internal || exit 1

echo
echo "== 3/4 运行时图 =="
"$PY" tools/render_runtime.py --edges "$OUT/edges.json" --out "$OUT/runtime" || exit 1

echo
echo "== 4/4 检查 =="
"$PY" judge/check_views.py --edges "$OUT/edges.json"
V=$?
"$PY" judge/check_flow.py --repo . --json
F=$?

echo
echo "产物：$OUT/static/static.svg  $OUT/runtime/runtime.svg"
echo "退出码：views=$V flow=$F"
exit $(( V || F ))
