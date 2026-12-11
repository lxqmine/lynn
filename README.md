# AE · 目录索引

> 这一版把仓库从"一堆并列脚本 + 一份大 README"改成**四层**：规格 → 抽取 → 图 → 检查。
> 每一层只依赖上一层，反向依赖一律视为缺陷（`scripts/check_flow.py` 会查）。

## 结构

```
agentic-engineering/
  README.md                 ← 本文件：唯一入口
  SPEC/                     ← 规格层（人写，工具不生成）
    00_ontology.md          ← 本体论：存在什么（E1–E6）
    01_views.md             ← 五视角的价值表（顶点/边/能保证/看不见）
    02_graph.md             ← 图的规格：节点粒度、边类型、精度三档、命名
    03_runtime.md           ← 运行时图：进程、通道、真源
    04_flow.md              ← 标准化流程（SOP）：从发现到合并
    05_metrics.md           ← 度量：环/孤岛/扇出/盲点/扇入集中度
  tools/                    ← 抽取与渲染层（机器执行）
    scan.py                 ← 抽边（AST + 正则），输出 edges.json
    render_static.py        ← 静态结构图（internal 边，SVG + DOT）
    render_runtime.py       ← 运行时图（进程视角，SVG + DOT）
    build.sh                ← 一条命令跑完：scan → 两张图 → 检查
  judge/                    ← 判定层（谓词 + 注册表 + 检查器）
    check_views.py          ← V1–V4（视角完整性）
    check_flow.py           ← F1–F4（流程合规：SOP 是否被执行）
    judge.py                ← 既有谓词（未改）
    registry.py             ← 既有判据注册表（未改）
  kb/                       ← 经验层（数据，不是代码）
    tails.jsonl  rules.jsonl  merged.jsonl
  drafts/  traces/          ← 草稿与运行痕迹
  out/                      ← 生成物（可删可重建，不进版本控制）
  archive/                  ← 旧目录（_bad / _rt / docs / scripts 旧件）的替身说明
```

## 三层命令

```bash
# 1. 抽边（对任意目标仓，不限于本仓）
python tools/scan.py --base F:/workspace/syne2 --out out/edges.json --stats

# 2. 出图
python tools/render_static.py  --edges out/edges.json --out out/static --focus internal
python tools/render_runtime.py --edges out/edges.json --out out/runtime

# 3. 检查
python judge/check_views.py --edges out/edges.json
python judge/check_flow.py  --repo . --edges out/edges.json
```

`tools/build.sh` 把三条串起来；`--focus internal` 只画仓内模块，外部包折叠成一个节点 `external`。

## 日常只跑一条

```bash
python sop.py check     # scan → views → flow → judge → concepts → occasions → bench
```

它给一张表和一句总判定，FAIL 的"下一步最小动作"写在最后面。
判定有四档，`SKIP` 表示**这次没测**，不是没问题。

两份纸配套：

- **`SOP.md`** —— 什么时候敲什么命令：开工 / 四类改动走哪个入口 / 改完必做三件 / 一轮结束 / 什么时候停下来问人。
- **`docs/SELF_AUDIT.md`** —— 这套东西能审到什么程度：四层边界（形状能自查、判据要打折、取舍只给候选、意义不能审），三个结构性缺陷（同源 / 无第三方 / 无时间序列），以及"自审只能证明没坏、证明不了对"。

## 与旧版的关系（不是删除，是改口径）

| 旧路径 | 现在 | 说明 |
| --- | --- | --- |
| `docs/ONTOLOGY.md` | `SPEC/00_ontology.md` | 内容保留，编号进 SPEC |
| `docs/VIEWS.md` | `SPEC/01_views.md` | 加了"精度三档"与"跨视角四边" |
| `scripts/edges.py` | `tools/scan.py` | 逻辑不变，改了位置与名字 |
| `scripts/check_views.py` | `judge/check_views.py` | 同上 |
| `AGENT_CHECK.md` | 留在根，但只作**判据总表** | 流程与图都在 SPEC 里 |
| `_bad/` `_rt/` | `archive/` | 旧草稿不删，移出主视线 |

旧的 `docs/`、`scripts/` 两个目录**暂时保留**（本仓 ACL 不允许 shell 移动文件，只能新写），但不再被 README 引用；等能写时一并归档。

## 一句话口径

**图不是给人看的，是给检查器看的。** 每一条边都必须带 `view`、带 `evidence`、带精度档（A/B/C）；画不出来的边进 `blind_spots`，比例超过 5% 就判定"这张图不能用"，而不是"代码不重要"。
