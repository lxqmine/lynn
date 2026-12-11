"""运行时探针：把"事态"记下来。

过程论里，一个事态（occasion）由三样东西定：它摄入了什么、它做成了什么、
它有没有留下痕迹。静态分析看不见这三样，只能看见图纸。

用法：

    from probe import Recorder
    rec = Recorder("trace.jsonl")

    with rec.occasion("load_prices", side=False) as o:
        o.input("file", path, recorded=path)      # 物理摄入，值已记录 → 可重放
        rows = read_csv(path)
        o.output("rows", len(rows))

    with rec.occasion("decide", side=True) as o:
        o.input("clock", "now", recorded=now)     # 记了值 → 可重放
        o.consume(prev_id)                        # 明确说"我用了这个产出"
        ...

刻意不做的事：
- 不做自动追踪（sys.settrace 会慢一个数量级，且看得见的和实际发生的不是一回事）
- 不记录局部变量（那是合生内部，不是摄入）
- 不在出错时补记（事态已经满足，补记就是篡改）

它只回答一件事：**这一轮跑下来，有没有事态是"无形地"发生的。**
"""

from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager

# 物理摄入：从"过去"取材料，且这份材料不一定能再来一次
PHYSICAL = {"file", "network", "db", "queue", "clock", "random", "env", "argv"}
# 概念摄入：本进程内可重算的东西
CONCEPTUAL = {"const", "type", "pure", "derived"}


class Occasion:
    """一个事态。begin 时开，正常退出时满足，异常退出时也满足（只是失败地满足）。"""

    def __init__(self, rec, name, side, tags, terminal=False):
        self.rec = rec
        self.id = uuid.uuid4().hex[:12]
        self.name = name
        self.side = side
        self.tags = tags
        self.terminal = terminal
        self.inputs = []
        self.outputs = []
        self.consumed = []
        self.err = None
        self._t0 = time.perf_counter()

    # --- 摄入 ---
    def input(self, kind, key, value=None, recorded=None):
        """声明一次摄入。

        recorded 是"这个值有没有被记下来"——不是"值大不大"。
        时钟、随机数、网络响应，只有记下当时的返回值才谈得上可重放；
        只写一句"读了时间"，等于什么都没记。
        """
        if kind not in PHYSICAL and kind not in CONCEPTUAL:
            raise ValueError(f"未知摄入类型: {kind}（物理 {sorted(PHYSICAL)} / 概念 {sorted(CONCEPTUAL)}）")
        self.inputs.append({
            "kind": kind,
            "key": key,
            "physical": kind in PHYSICAL,
            "recorded": recorded is not None,
            "preview": _brief(recorded if recorded is not None else value),
        })

    def skip(self, what, why=""):
        """否定摄入：明明该读，却主动跳过。

        这是最难发现的病——形状全对，只是那一份材料没进去。
        """
        self.inputs.append({
            "kind": "skipped",
            "key": what,
            "physical": False,
            "recorded": False,
            "preview": why,
        })

    # --- 产出 ---
    def output(self, key, value=None):
        self.outputs.append({"key": key, "preview": _brief(value)})

    def consume(self, occasion_id, key=""):
        """声明"我用了某个事态的产出"。没有这一句，上游就是悬空满足。"""
        self.consumed.append({"from": occasion_id, "key": key})

    # --- 内部 ---
    def _end(self, phase="end"):
        self.rec._write({
            "occ": self.id,
            "name": self.name,
            "phase": phase,
            "t": time.time(),
            "ms": round((time.perf_counter() - self._t0) * 1000, 3),
            "side": self.side,
            "terminal": self.terminal,
            "tags": list(self.tags),
            "in": self.inputs,
            "out": self.outputs,
            "used": self.consumed,
            "err": self.err,
        })


class Recorder:
    def __init__(self, path="trace.jsonl", echo=False):
        self.path = path
        self.echo = echo
        d = os.path.dirname(os.path.abspath(path))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)

    def _write(self, row):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if self.echo:
            print(f"[occ] {row['name']} {row['ms']}ms "
                  f"in={len(row['in'])} out={len(row['out'])} err={row['err']}")

    @contextmanager
    def occasion(self, name, side=False, terminal=False, **tags):
        o = Occasion(self, name, side, tags, terminal=terminal)
        try:
            yield o
        except Exception as e:  # noqa: BLE001 — 事态失败了也要满足，否则记录里就少一段
            o.err = f"{type(e).__name__}: {e}"
            o._end()
            raise
        else:
            o._end()


def _brief(v, n=80):
    """预览不是值本身。要看值去读输入文件，别指望 trace。"""
    if v is None:
        return None
    s = str(v)
    return s if len(s) <= n else s[:n] + "…"


def main():
    import argparse
    ap = argparse.ArgumentParser(prog="probe")
    ap.add_argument("--path", default="trace.jsonl")
    a = ap.parse_args()
    rec = Recorder(a.path, echo=True)
    with rec.occasion("probe_selftest", side=False) as o:
        o.input("const", "answer", recorded=42)
        o.output("ok", True)
    print(f"wrote {a.path}")


if __name__ == "__main__":
    main()
