# 03 · 运行时图规格

> 结构图回答"谁 import 谁"，运行时图回答"**谁在什么时候动什么数据**"。
> 两者不能混画：一个模块可以 import 另一个模块但从不调用；一个进程可以写表却不 import 任何业务代码（脚本直连库）。

## 1. 顶点（运行时的四类实体）

| 实体 | 命名 | 判据（怎么从代码里认出来） |
| --- | --- | --- |
| 进程 | `proc:<名>:<端口>` | `uvicorn`/`node xxx.mjs`/`python -m` 的启动行 |
| 定时 | `cron:<HH:MM>` / `cron:<weekly>` | `.sdd/cron.json` 或 DSH schedule 的 `rrule` |
| 存储 | `db:<schema.table>` / `fs:<路径>` | SQL 字面量、路径常量 |
| 外部 | `ext:<域名>` | `http(s)://` 的主机名 |

## 2. 边（方向 = 数据流向，不是调用方向）

| kind | 语义 | 例 |
| --- | --- | --- |
| `writes` | 进程/定时任务写存储 | `cron:15:40 writes db:raw.quote` |
| `reads` | 进程读存储 | `proc:uvicorn:4321 reads db:metric.daily` |
| `calls` | 进程调外部 | `cron:16:30 calls ext:push2ex.eastmoney.com` |
| `serves` | 进程向浏览器提供静态资源 | `proc:uvicorn:4321 serves fs:web/out` |
| `scheduled_by` | 任务被谁排班 | `proc:pipeline scheduled_by cron:15:40` |

**规矩：读路径与写路径必须能分开看。** 图上默认画写（实线）与读（细灰线）两套，混在一起会掩盖"同一张表被两边写"这类灾难。

## 3. 我们的实际运行时（2026-12）

```
浏览器 ──HTTP──> proc:uvicorn:4321 ──读──> db:metric.* / db:raw.*  (只读)
                        │
                        └──serves──> fs:web/out（Next 静态导出）
cron:15:40 ──> proc:pipeline(七步) ──写──> db:raw.quote / db:raw.zt / db:metric.regime
cron:16:30 ──> proc:report ──写──> fs:reports/*.md|html|pdf
cron:03:00 ──> proc:social ──写──> fs:knowledge/社交平台输入/**
cron:23:45 ──> proc:publish ──推──> ext:github.com / ext:api.github.io
proc:uvicorn:4321 ──读──> db:judge.claim（唯一写入口 POST /api/v1/claims）
```

三条硬约束（图上写成红框）：

1. **请求路径不出网**：`proc:uvicorn` 没有任何 `calls ext:` 边。有就是缺陷。
2. **只有一个写入口**：`db:judge.claim` 的写边只允许来自 `proc:uvicorn:4321` 的 POST。
3. **pipeline 与 uvicorn 不共享连接池**：两条进程各自连库，图上不画进程间通道。

## 4. 画法与检查

- 画出 `writes` 与 `reads` 两套边；同一实体既有写又有读时，用双线框标"读写混合"，写进报告。
- 每个 `cron:` 节点必须能指回 `.sdd/cron.json` 的一条记录，否则标 `orphan_cron`。
- 每个 `db:` 节点必须有至少一条写边，否则标 `dead_table`（这是"建了没人写"）。
- 每个 `ext:` 节点必须有至少一个 `calls` 边的来源，否则说明它是从注释里抄来的。

## 5. 失效条件

1. 进程名与端口写死在文档里而不是从启动命令抽出来 → 图会过期。
2. 连接池跨进程共享（目前没有，但未来若用 pgbouncer 需重画）。
3. 定时任务被 DSH 之外的东西触发（手动跑脚本）时，图上会缺边。
4. 一次任务写多张表但只画了主表 → 需要用 `--all-tables` 重画。
