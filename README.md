# 检查官（Auditor）

一个**能往里合东西**的代码审查角色，不是一套写死的判据。

它的立场：软件工程里能机器验的部分（拓扑、契约、生命周期、孤岛）写成谓词；
验不了的部分（这是不是一个 bug、值得不值得修）留给人和 AI，机器只出候选。

---

## 三层

```
AGENT_CHECK.md        核心文档：关键词 → 判据，机器可读，由 registry.py 生成
   ↑ 生成
scripts/registry.py   注册表：每条判据的规格（问什么 / 保证什么 / 看不见什么 / 有没有样本）
   ↑ 调用
scripts/judge.py      实现：谓词 over facts
   ↑ 输入
scripts/facts.py      AST 事实层：imports / defs / calls / strings，带行号
```

判据之外还有一条经验链：

```
一次观察 --note--> kb/tails.jsonl --攒够--> drafts/ --人填--> kb/rules.jsonl
                                                      --merge--> kb/merged.jsonl
```

**规矩不是一次长出来的。** 同一个毛病在五个地方冒头，每次都不够立一条规矩，
攒到某一天才突然清楚「这是一件事」。`integrate.py` 就是干这个的。

---

## 目录

```
AGENT_CHECK.md      判据总表（生成物，不要手改）
README.md           本文件
kb/                 经验：rules 判据 / cases 案例 / verdicts 判词 / tails 观察 / merged 合并
drafts/             攒够但还没人点头的草稿
docs/               设计文档（kb.schema / AUDIT_TEMPLATE / SCORE）
scripts/            全部工具
traces/             运行轨迹（field.jsonl 实战账 / review_ledger.jsonl 分数账）
_bad/               坏样本夹具（--guard 用）
```

---

## 日常三个动作

**1. 查一个项目**

```bash
cd scripts
python facts.py --base <项目> --out facts.json
python registry.py --run --facts facts.json      # 出 findings
```

看到 findings 先看它的 `cannot`。能在 `cannot` 里找到反例，直接否掉。

**2. 记一次观察**（这是它变强的唯一途径）

```bash
python integrate.py --note <信号名> --hit "在哪见到的"
python integrate.py --stats                       # 看攒到几分
```

信号名要短、要能重复（`prev_close_snapshot`、`true_assert`），不要写成一句话。

**3. 升格与合并**

```bash
python integrate.py --drafts        # 够格的起草
# 手填草稿里的 TODO，改成 status=active
python kb_merge.py --merge          # 合并、查同 id 冲突、查同标题应合并
```

---

## 判据现在的能力（客观）

| 判据 | 级别 | 说明 |
|---|---|---|
| `cycle` 环依赖 | 可参考 | 图论，前提是边定义对 |
| `island` 孤岛 | 可参考 | 已排除包/入口/测试 |
| `contract_dup` 同名类字段打架 | 可参考 | 真抓到过 `BacktestResult` 撞名 |
| `file_oversize` 文件过载 | 可参考 | 阈值 800 行 |
| `fanout` / `god_module` | 仅提示 | 阈值靠人定，会误报 |
| `articulation` 割点 | 仅提示 | 叶子天然断开，噪声大 |
| 运行时 / 误判率 | 空白 | 还没有判据 |

样本对 20 个（8 正 12 负）；实战三轮 29 条输出、11 条误报已定位根因。
**精确率 0.62，只在 mvf 一个项目上验过。** 换项目还准不准，没有证据。

---

## 三条禁令

1. **分数不是证据。** 判据和被测对象同源时，分数只能说明"没触发"，不能说明"没问题"。
2. **别往 word list 里塞项目专名。** 那是在给一个项目写定制脚本，换个项目全是误报。
3. **改判据必须另有一套判据审。** 否则自迭代的终点是把过不了的检查删掉。

---

## 版本管理

每次扫完一个项目、每记一次观察，都落盘（`traces/`、`kb/`），随 git 一起走。
这样别人拿到仓库，看到的不只是"现在有什么判据"，还有"这些判据是怎么长出来的、
哪条被证伪过、哪条还在等次数"。
