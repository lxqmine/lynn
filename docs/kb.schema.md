# 检查官知识库 schema v1

定位改一句话：它不是"一套判据"，是**一个能往里合东西的东西**。判据只是它当前能自动化的那部分。

## 三种条目，因为精华的成熟度不同

| 形态 | 什么时候用 | 能不能自动跑 |
|---|---|---|
| `rule` | 能写成谓词，能造样本对 | 能 |
| `case` | 有具体代码，但还没抽象成谓词 | 不能，靠召回 |
| `verdict` | 连样本都难复现，只有一个人一句话 + 当时情境 | 不能，靠人 |

三种都要，缺一种就会出问题：只有 rule → 学不到新东西（写不出谓词的经验全丢）；只有 verdict → 不可执行。

## 字段

```jsonc
// kb/rules.jsonl
{"id":"R-THRESHOLD-FREQ","kind":"rule","title":"写死阈值必须与调用频率匹配",
 "claim":"阈值 N 的含义依赖被观测事件的频率；两者不匹配时机制静默失效",
 "bad":"ready_at=12 但只在调仓日 observe，10 天一调 → 400 天攒 8 个样本",
 "good":"ready_at 由 调仓间隔 × 期望样本数 算出，或 observe 改日频",
 "fail_when":"事件天然稀疏（真·低频信号），此时固定阈值反而对",
 "signal":["ready_at","min_obs","threshold","sample_count"],
 "since":"2026-12-09","basis":"mvf 实测：样本 8→77 权重才分化",
 "src":"mvf/env/effectivity","status":"active","version":1}

// kb/cases.jsonl
{"id":"C-PREVCLOSE-ORDER","kind":"case","title":"循环末尾复制快照导致差分恒 0",
 "snippet":"prev = prices.copy()  # 写在循环末尾\n...\nprices = prices*(1+ret)\n...\nret = 0.12*(prices/prev - 1)  # 恒为 0",
 "why":"复制发生在更新之后，prev 与 prices 是同一份对象",
 "detect":"凡是 x/y-1 形态的差分，先确认两端快照的复制点在更新前还是后",
 "signal":["copy()","prev_","shift(","pct_change"],"since":"2026-12-09",
 "src":"mvf/data/synthetic.py:116","status":"active","version":1}

// kb/verdicts.jsonl
{"id":"V-SCORE-SPLIT","kind":"verdict","title":"满分与不合格清单并存 = 计分与清单背离",
 "say":"分数是派生量，和清单不一致时先查计分公式，不要信分数",
 "context":"review.py 缺 1 项得 5 分却仍记 fail",
 "by":"YG","since":"2026-12-08","status":"active","version":1}
```

必填：`id / kind / title / signal / since / status`。
`fail_when` 只有 rule 有，但它是这条规则的一半价值——**没有失效条件的判据会被用过头**。

## 合入规则（比采集重要）

1. **同 id 覆盖，版本 +1**。旧版不删，标 `superseded`，写进 `history`。经验是叠出来的，不是替换出来的。
2. **同 title 不同 id** → 合并，保留两个 src，id 取更抽象的那个。重复是知识库的死因，不是数量问题。
3. **冲突**（同一 signal 下两条 claim 相反）→ 都保留，各自标 `tension_with`。冲突本身就是最有价值的条目，说明还没想清楚。
4. **超过 90 天没被召回、也没被引用** → 标 `stale`，不删。它会自己回来。
5. 每条必须有 `src`（文件:行 / 会话 / 谁说的）。没出处的条目进 `drafts/`，不进 kb。

## 召回

不是全量跑。是"看到某种形状才想起来"。
`signal` 是触发器：扫到 `prev_` 就翻出 `C-PREVCLOSE-ORDER`，扫到 `ready_at` 就翻出 `R-THRESHOLD-FREQ`。

召回命中一次，记一次 `used++`。用得多的往前提，从来没被召回的沉下去。
这就是它"长"的方式——不是加规则，是**让对的条目在对的时候出现**。

## 一轮审查的三件事

1. 跑 rule 层，出 findings。
2. 扫 signal，召回 case / verdict，附在 findings 旁边当"以前踩过"。
3. 这次有没有新东西？有新东西必须落一条到 `drafts/`，没有就写 `"learned": 0`——**空着也要记，否则会以为每次都在长**。
