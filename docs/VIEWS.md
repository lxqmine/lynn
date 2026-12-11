# 五个基本视角：顶点与边（软件工程口径）

> 思想来自范畴论（对象与态射、纤维化、延拓），**但落地全部用软件工程术语**。
> 一个视角 = 一张图：`V`（顶点）与 `E`（边）。不同视角的顶点可以是同一个物理东西的不同身份，
> 例如 `server/app/api/__init__.py` 在空间视角是「模块顶点」，在运维视角是「HTTP 路由宿主」。

版本 v1 · 2026-12-10

---

## 0. 为什么先定视角，而不是先定判据

判据是「读一个量、比一个阈值」。**量属于哪个视角，决定了这条判据能不能和别的判据合成。**
把「孤岛」（空间）和「硬编码」（运维）放进同一张表比大小，是尺度混用；
混用之后无论怎么调阈值都调不对，因为两个量本来不同量纲。

规矩三条：

1. **一条判据只属于一个视角**。跨界同时成立，必须写成两条，再用「联合判据」显式声明。
2. **每条边必须带 `kind` 与 `evidence`（file:line）**。没有证据的边不进图，只进「抽不到」清单。
3. **抽不到是结论，不是缺陷**。静态图抽不到的边（反射、子进程、配置驱动），写进 `blind_spots`；判据读它之前必须知道。

---

## 1. 空间视角（Space）——静态结构

**问的是**：代码由哪些单元组成，谁依赖谁。

| | 内容 | 例子 |
|---|---|---|
| 顶点 V | 模块 / 包 / 文件 | `server.app.percept.impl.own` |
| 边 E | 依赖（import / 引用） | `A → B`（A 要 B 存在才能工作） |
| 边 kind（强） | `py_import`／`py_from_import`／`js_import`／`js_require`／`js_dynamic_import` | 静态可判 |
| 边 kind（弱） | `py_dynamic_import`（`importlib`/`__import__`/`import_module`） | 只抽常量参数；变量参数进 `blind_spots` |
| 边 kind（弱） | `py_subprocess`（`subprocess`/`os.system` 的字符串命令） | 抽到「调了哪个脚本」，抽不到被调脚本再依赖谁 |
| 边 kind（弱） | `string_entry`（`getattr`/`eval`/`entry_points`/插件注册表） | 只报位置，不建边 |

**能保证**：静态 import 图的无环性、孤岛、扇出离群，按文件/模块可复算。
**看不见**：反射调用、插件加载、配置驱动入口、跨语言（`node` 调 `python`）、跨进程。

## 2. 时间视角（Time）——生命周期

**问的是**：东西什么时候存在，什么时候不该再存在。

| | 内容 |
|---|---|
| 顶点 V | 实体：进程、连接池、任务、迁移、缓存条目、文件句柄、断言（claim） |
| 边 E | 「先于」「持有」「释放」「幂等」 |
| 边 kind | `migration_order`（迁移序号）、`lifecycle_hold`（谁创建谁释放）、`cron_before`（任务的时间先后）、`claim_expiry`（断言到期关系） |

**能保证**：迁移序号单调、连接池有创建点与释放点、cron 之间有先后。
**看不见**：运行期泄漏（要堆快照）、真实耗时、时钟漂移。

## 3. 运维视角（Ops）——能不能改、改了谁知道

**问的是**：谁有权改什么，改动的痕迹在哪。

| | 内容 |
|---|---|
| 顶点 V | 配置项、环境变量、常量、开关、部署单元、告警 |
| 边 E | 「读」「写」「覆盖」「默认值回退」 |
| 边 kind | `env_read`、`config_read`、`constant_dup`（同一阈值多处各写一遍）、`override`（部署配置覆盖代码默认） |

**能保证**：环境变量只有一个读入口、同一常量只有一个定义、覆盖关系可追。
**看不见**：被 shell 注入的变量（`export` 之后才存在）、容器/CI 注入的、人手改的服务器配置。

## 4. 环境视角（Environment）——外部世界

**问的是**：系统靠哪些外部东西活着，它们坏了会怎样。

| | 内容 |
|---|---|
| 顶点 V | 外部服务、数据源、文件路径、代理/隧道、鉴权凭据 |
| 边 E | 「调用」「依赖」「退避」 |
| 边 kind | `http_call`（URL 常量）、`db_table_read`／`db_table_write`（SQL 里的表名）、`file_path`（路径常量）、`credential_ref`（密钥来源）、`gateway`（隧道/代理） |

**能保证**：每个外部域名有调用点、每张表有读写点、每条凭据有来源。
**看不见**：动态拼的 URL、运行时才出现的凭据、DNS 层面的失败。

## 5. 演化视角（Evolution）——变更的形状

**问的是**：这地方改过几次、是怎么改的、下次会怎么改。

| | 内容 |
|---|---|
| 顶点 V | 变更（commit / patch / refactor）、断言、经验条目 |
| 边 E | 「归并」「替代」「反复」「未收口」 |
| 边 kind | `change_touches`（一次变更碰了哪些文件）、`refactor_merges`（重构归并了哪几条补丁）、`recurrence`（同一毛病第 n 次出现）、`claim_verdict`（断言被判 hit/miss） |

**能保证**：同文件改动频率、补丁未收口的堆积、经验条目复现次数。
**看不见**：为什么改（动机只在本子与提交信息里）、改之前的替代方案。

---

## 6. 视角之间的边（跨视角）

跨视角的边必须**显式声明**，不许默认存在。目前只认四条：

| 跨视角边 | from → to | 含义 | 例子 |
|---|---|---|---|
| `serves` | 空间 → 运维 | 某模块承载某部署单元 | `server/app/main.py` 承载 `uvicorn:4321` |
| `schedules` | 时间 → 空间 | 定时任务触发某脚本 | cron → `tools/pipeline/daily.py` |
| `reads` | 空间 → 环境 | 模块调外部服务 | `tools/finance/ingest.py` → `push2.eastmoney.com` |
| `records` | 空间 → 演化 | 模块写变更/断言账本 | `tools/sdd/change.mjs` → `.sdd/change.json` |

**判据**：任何跨视角的检查（例如「这个模块既没人 import 又没人调度」）必须写成两条独立检查加一条联合说明，否则就是第 0 节说的尺度混用。

---

## 7. 静态依赖到底靠什么抽（精度分三档）

| 档 | 手段 | 能抽到 | 抽不到的后果 |
|---|---|---|---|
| A 静态可判 | AST：`import` / `from … import`；正则：`require(`、`import(` | Python/JS 的显式依赖 | 无 |
| B 需常量 | AST + 字面量：`importlib.import_module("a.b")`、`subprocess.run(["python","x.py"])`、`fetch("/api/v1/x")` | 参数是字面量时能建边 | 参数是变量时进 `blind_spots`，不建边 |
| C 抽不到 | 反射、`getattr`、插件入口、配置驱动、运行时注入 | 只记位置 | **必须写「这张图在此处不完整」**，不能当成"没有依赖" |

**这条是诚信线**：把 C 档当成"没有依赖"，会让所有孤岛判据变成假红或假绿。syne2 上就踩过——`blend.py` 被判孤岛，实际是 `api/extra.py` 里现算、`blend` 闲置；不是没人引用，是架构上没人用。

---

## 8. 与既有脚本的对接

| 已有 | 新加 | 关系 |
|---|---|---|
| `scripts/facts.py`（只 Python、只 import） | `scripts/edges.py`（多 kind、多视角、带 view 标签） | `edges.py` 是超集；`facts.py` 不动，供旧判据继续用 |
| `scripts/judge.py` 的 `cycle`/`island` | `scripts/check_views.py` | 旧判据吃 `facts.json`，新检查吃 `edges.json`；两边都能跑 |
| `docs/ONTOLOGY.md` 的 27 概念 | `docs/VIEWS.md` 的五视角 | 概念挂视角（`view:` 字段），一个概念只许挂一个 |
