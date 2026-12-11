# 02 · 图规格（节点、边、精度、命名）

> 这张图是**结构图**，不是架构图。区别：架构图画"应该怎么连"，结构图画"代码里实际怎么连"。
> 判据只有一条：**每条边都能指回一行源码**。指不回去的，进 `blind_spots`。

## 1. 节点粒度

| 层 | 节点 | 粒度 | 例 |
| --- | --- | --- | --- |
| L1 | 文件 | 一个源文件 | `server/app/api/extra.py` |
| L2 | 模块 | 一个包/目录（有 `__init__.py` 或 `index.js`） | `server/app/percept` |
| L3 | 组件 | 人为划分的职责块（写在 `manual/areas.json`） | `area:judge.claim` |

**默认画 L2。** L1 只在排障时用（`--level file`），L3 只用于跨视角边与度量。

## 2. 边类型与精度

| kind | 视角 | 精度 | 抽取方式 |
| --- | --- | --- | --- |
| `py_import` | 空间 | A | AST `Import` |
| `py_from_import` | 空间 | A | AST `ImportFrom`（相对导入记 B） |
| `js_import` | 空间 | A | `import … from '…'` |
| `js_require` | 空间 | A | `require('…')` |
| `py_dynamic_import` | 空间 | B | `importlib.import_module("<字面量>")` |
| `js_dynamic_import` | 空间 | B | `import("<字面量>")` |
| `http_call` | 空间或运维 | B | `fetch("(/api/…)")`、`urlopen("http…")` |
| `db_table_read` / `db_table_write` | 空间 | B | SQL 字面量里的 `schema.table`（含点号才算） |
| `env_read` | 运维 | B | `os.environ[">…"]`、`process.env.…` |
| `py_subprocess` | 运维 | B | `subprocess.run(["git", …])` 首元素 |
| `file_path` | 空间 | B | 路径常量 |
| `migration_order` | 时间 | A | 迁移文件名相邻序号 |
| `cron_before` | 时间 | B | cron 表里的先后 |
| `change_touches` | 演化 | A | `change.json` 的 `area` |
| `claim_verdict` | 演化 | A | 断言与裁决的配对 |
| `serves` / `schedules` / `reads` / `records` | 跨视角 | **人工** | 只能人在本文件第 4 节写 |

## 3. 命名

- 节点 id：仓内相对路径，POSIX 分隔符，不带扩展名。`server/app/api/extra`
- 包节点：`server/app/percept`（不带 `__init__`）
- 外部节点：`external:<包名>`，所有第三方折叠成一层，不展开内部
- 数据库节点：`db:raw.quote`（`db:` 前缀 + `schema.table`）
- 进程节点：`proc:uvicorn:4321`、`cron:16:30`、`job:pipeline`

## 4. 手工边表（跨视角，工具抽不到）

放在 `manual/edges.tsv`，四列，TAB 分隔：

```
from	to	kind	evidence
server/app/main	proc:uvicorn:4321	serves	server/run.cmd 第 8 行启动 uvicorn app.main:app
cron:16:30	tools/report/tag	 schedules	DSH cron schedule-987e461b 提示词第 2 步
server/app/core/config	APP_DATABASE_URL	reads	config.py 第 33 行 os.environ["
tools/sdd/change	.sdd/change.json	records	change.mjs 第 60 行 fs.writeFileSync
```

`scan.py --manual manual/edges.tsv` 会把它们并进 `edges.json`，`view` 取 `cross`。
**没有这张表，V3 永远是 0 条 —— 那不是"没有问题"，是"没有测"。**

## 5. 图怎么画

- 布局：按目录分层（`a/` 在第 1 列，`a/b/` 第 2 列），同层按扇入降序，减少交叉。
- 颜色：节点按目录组着色；边按 kind 分线型（实线 A、虚线 B、点线人工）。
- 只画 `scope=internal` 的边；外部依赖折叠成单个 `external` 节点并在图例标注数量。
- 标注三类异常：**环**（红）、**孤岛**（灰虚线框）、**扇出 > 15**（粗边框）。
- 输出的 SVG 必须自带 `<title>`，鼠标悬停能看到 `evidence`；否则这张图不可审。

## 6. 这张图的失效条件

1. 反射/插件/配置驱动的边超过 5%（盲点比例过高）。
2. 接口改名导致拓扑假性改善（同一个环换了名字）。
3. 单文件超过 1,000 行时 L2 粒度掩盖内部结构（此时必须降到 L1）。
4. `manual/edges.tsv` 停更 —— 跨视角边一旦锈住，图就退回"只有空间一张"。
