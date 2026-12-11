"""运行时夹具：同一个流程，两种写法。

bad  版每一处都"看着能跑"：异常吞了、时钟读了不记、返回值丢了、发出去的东西没人接。
good 版每一处都接上：记录摄入值、显式消费上游产出、末端标记 terminal。

跑法：
    python _rt/demo_rt.py --mode bad  --trace _rt/bad.jsonl
    python _rt/demo_rt.py --mode good --trace _rt/good.jsonl
    python scripts/occasions.py --path _rt/bad.jsonl
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

from probe import Recorder  # noqa: E402


def _read_prices():
    """假装读行情。"""
    return [10.0 + i * 0.1 for i in range(50)]


def _decide(prices, now):
    # 一个真实的判断长这样：涨得多的买
    return [i for i, p in enumerate(prices) if p > 10.3][:3]


def _risk(orders):
    return len(orders) <= 5


def run_bad(rec):
    with rec.occasion("load_prices") as o:
        o.input("file", "prices.csv", recorded="prices.csv")
        prices = _read_prices()
        o.output("prices", len(prices))
        # 产出没人接：下一步不声明 used，直接自己再读

    with rec.occasion("decide") as o:
        o.input("clock", "now", value=time.time())   # 读了时间，但没记值
        try:
            orders = _decide(prices, time.time())
        except Exception:
            orders = []
        o.output("orders", len(orders))

    with rec.occasion("risk_check") as o:
        try:
            ok = _risk(orders)
        except Exception:
            ok = True            # 风控挂了就当通过 —— 否定摄入
        o.skip("风控明细", "拿不到，先放过")
        o.output("ok", ok)

    with rec.occasion("send_order", side=True) as o:
        # 有副作用，什么都没记
        if orders:
            print(f"[bad] 发出 {len(orders)} 单")


def run_good(rec):
    with rec.occasion("load_prices") as o:
        o.input("file", "prices.csv", recorded="prices.csv")
        prices = _read_prices()
        o.output("prices", len(prices))
    b1 = o.id

    with rec.occasion("decide") as o:
        o.consume(b1, "prices")                    # 显式说"我用了上一段的产出"
        now = time.time()
        o.input("clock", "now", recorded=now)      # 记了值 → 可重放
        orders = _decide(prices, now)
        o.output("orders", len(orders))
    b2 = o.id

    with rec.occasion("risk_check") as o:
        o.consume(b2, "orders")
        ok = _risk(orders)
        o.input("derived", "orders", value=orders)  # 纯概念摄入，可重算
        o.output("ok", ok)
    b3 = o.id

    with rec.occasion("send_order", side=True, terminal=True) as o:
        o.consume(b3, "ok")
        if orders:
            print(f"[good] 发出 {len(orders)} 单")
        o.output("sent", len(orders))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["bad", "good"], default="bad")
    ap.add_argument("--trace", default="_rt/trace.jsonl")
    a = ap.parse_args()
    if os.path.exists(a.trace):
        os.remove(a.trace)          # 每次跑新的，不然两次结果混在一份里
    rec = Recorder(a.trace, echo=False)
    (run_bad if a.mode == "bad" else run_good)(rec)
    print(f"{a.mode} -> {a.trace}")


if __name__ == "__main__":
    main()
