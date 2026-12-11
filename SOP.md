# SOP — 这个仓库怎么用

> 这不是规范，是操作流程。每一节对应一条能直接敲的命令。
> 规范在 `SPEC/`，概念在 `docs/ONTOLOGY*.md`，这张纸只管"什么时候敲什么"。

---

## 0 一句话

动代码之前先跑一次，红了就按它给的"下一步最小动作"做，不红再动。

```
python sop.py check
```

总判定有四档，含义不一样：

| 档 | 意思 | 该怎么办 |
|---|---|---|
| PASS | 这一项跑了，没发现问题 | 继续 |
| WARN | 跑了，有问题但不致命 | 看 detail 里那句阈值，决定这次修不修 |
| FAIL | 跑了，问题致命 | 停下，先修这个 |
| SKIP | **没跑**（不是没问题） | 看 detail 里的原因，是"流程没在用"还是"工具没实现" |

---

## 1 开工（30 秒）

```
python sop.py check
```

看两样：

1. 总判定是什么；
2. 表格里有没有 SKIP。

`FAIL` 的下一步写在最后面；`SKIP` 要单独看 —— 现在 `flow` 常年 SKIP，因为仓库里没有
`proposals/` 和 `.sdd/`。这说明**流程这一层还空着**，不代表流程没问题。

---

## 2 手上这件事属于哪一类

四种改动，四个入口，走错门会被 `check_flow.py` 判红。

| 你手上是什么 | 走哪条 | 落到哪 | 判据 |
|---|---|---|---|
| 觉得某处不对，但还没有证据 | **断言** | `python sop.py claim "..."` | F1：`condition` / `invalidates` / `expires_d` 三项不能空 |
| 已经有证据，要修 | **补丁** | `.sdd/change.json` 加一条 `layer:"patch"` + `due` | F2：`due` 到期没做完即红 |
| 只改结构，不改行为 | **重构** | `.sdd/change.json` `layer:"refactor"` + `verified_by` | F3：`verified_by` 不能等于作者 |
| 要加一个以前没有的能力 | **新能力** | 先改 `SPEC/`，再写代码 | F4：SPEC 没改就动代码即红 |

默认走**补丁**。这个判断写死在 `change.py` 里，不靠人拍脑袋。

断言写进去长这样：

```
python sop.py claim "occasions 的 consume 漏写时应该报 dangling 而不是静默通过" \
  --condition "消费方没声明 consume" \
  --invalidates "occasions 判定阈值" \
  --days 14
```

---

## 3 改完必做三件

### 3.1 总判定不能变差

```
python sop.py check
```

改动前后的总判定要对比。变差就是回归，不管新加的东西看起来多对。

### 3.2 动了判据就跑 bench

```
python scripts/bench.py
```

只要改了 `scripts/judge.py`、`scripts/scan.py`、`scripts/facts.py`、`judge/check_*.py`
里的任何一行，这一条就必须过。

过了说明**旧案例没坏**，不说明新判据对。这两件事别混。

### 3.3 改了行为就给出同一个数

有输出的改动，要能报出"改前 X，改后 Y"。

- mvf 那两个：`demo` 的 `0.6094 / 6.906 / 12.9 / 0.0156` 拆 pipeline 之后**逐位相同**，
  才算"只改结构没改语义"；
- 如果数字变了而又说"没改语义"，那就是改坏了。

---

## 4 一轮结束

```
python sop.py week
```

它做两件事：

1. 打 `integrate.py --stats` —— 看哪个信号攒够了（`有效次数 ≥ 3` 且命中率 `≥ 0.5`）；
2. 列 `drafts/` —— 看有没有等你点头的条目。

攒够的信号会自己起草一份 `drafts/D-xxx.jsonl`，里面全是 `TODO：`。
**观察次数够了不等于话说得清**，起草只是把它摆到桌上，升不升格还是人说了算。

这一轮如果发现了真东西：

- 真问题 → `kb/cases.jsonl`（写 `snippet` / `why` / `detect`）
- 误报 → 也进 `kb/cases.jsonl`，但标 `false_positive`（**误报不记，判据就永远不知道自己钝了**）

---

## 5 什么时候停下来问人

这四种我不自己拍：

1. 判据要不要改（改了就等于换了尺子，而尺子不该由被量的东西来定）；
2. 阈值要不要动；
3. 这条 finding 是真问题还是设计取舍；
4. 新能力的边界在哪。

除此之外都可以自己往前走。

---

## 6 三件不要做的事

1. **别在同一轮里既改判据又改对象。**
   两边一起动，涨分说明不了任何事 —— 你没法知道是代码变好了还是尺子变松了。

2. **别把"检查通过"当成"结论正确"。**
   `35/35` 只说明七条判据没话说，不说明这个系统是对的。

3. **别为了过线去改阈值。**
   阈值是量出来的，不是谈出来的。真觉得过不去，先看是不是样本不对。

---

## 附：现在这张表长什么样（2026-12-10）

```
scan        PASS  142 边 / 盲点 7 (4.7%) / 人工边 0
views       WARN  V1:PASS / V2:PASS / V3:WARN / V4:WARN
flow        SKIP  F1–F4 全 0 条（没有 proposals/ 与 .sdd/），流程未被使用
judge       PASS  19 模块 / 4915 行 / 4 边 · findings 0
concepts    PASS  坐标齐全、失效条件齐全、实现与 judge 对得上
occasions   PASS  坏样本命中 12 条 / rc=0
bench       PASS  跑 20 个案例，0 个不符合预期
总判定：WARN
```

两条 WARN 的内容：

- `V3` 人工边 0 条 < 10 —— 跨视角的四类边（serves/schedules/reads/records）工具抽不出来，
  必须人写进 `manual/edges.tsv`，现在一条都没写。
- `V4` 抽取器齐全但三个视角零边 —— `env` / `evo` / `time` 缺的是**数据**不是工具
  （没有 manifest、没有 change.json、没有 migrations 目录）。
