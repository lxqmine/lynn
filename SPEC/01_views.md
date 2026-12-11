# 01 · 五视角（价值表）

> 一个视角 = 一组顶点 + 一组允许的边 + 一句"它能保证什么" + 一句"它看不见什么"。
> 没有"看不见什么"的视角不算视角，算信仰。

| # | 视角 | 顶点 V | 边 E | 边 kind | 能保证 | 看不见 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **空间** | 文件、模块、包、DB 表 | 结构依赖 | `py_import` `py_from_import` `js_import` `js_require` `db_table_read` `db_table_write` | 有没有环、孤岛、扇出过载、层间倒挂 | 运行时顺序、并发、成败 |
| 2 | **时间** | 迁移、cron、任务、阶段 | 先后关系 | `migration_order` `cron_before` `step_order` | 顺序对不对、有没有跳步 | 单次执行是否成功 |
| 3 | **运维** | 进程、端口、外部服务、环境变量 | 监听/依赖/调用 | `listens` `env_read` `http_call` `py_subprocess` | 谁依赖什么环境、谁出网、谁是单点 | 值正确性、可用性 |
| 4 | **环境** | 部署形态、依赖版本、镜像 | 声明→实际 | `declares` `installed` | 契约与实现是否一致 | 人怎么用它 |
| 5 | **演化** | 变更、断言、经验条目 | 归属与取代 | `change_touches` `refactor_merges` `claim_verdict` | 改动是否留痕、断言是否结账 | 决策质量、运气 |

## 跨视角只允许四条边

| 边 | 从 → 到 | 语义 | 例 |
| --- | --- | --- | --- |
| `serves` | 空间 → 运维 | 这个模块被哪个进程装载 | `server/app/main.py serves uvicorn:4321` |
| `schedules` | 时间 → 空间 | 这个 cron 触发哪个脚本 | `cron:16:30 schedules tools/report/verify.mjs` |
| `reads` | 空间 → 环境 | 这个模块读哪个环境变量 | `server/app/core/config.py reads APP_DATABASE_URL` |
| `records` | 空间 → 演化 | 这个模块写哪张账 | `tools/sdd/change.py records .sdd/change.json` |

**注意：这四条边工具抽不出来，必须人在 `SPEC/02_graph.md` 的边表里写，`scan.py --manual` 读它。**
上一轮 V3 报"跨视角 0 条"就是这条规矩的反面教材：不是不存在，是我们没写。

## 静态依赖的精度三档

| 档 | 判据 | 例 | 处理 |
| --- | --- | --- | --- |
| **A** | AST 静态可判 | `import a.b`、`from .x import y`、`require('x')` | 直接建边 |
| **B** | 需要常量才算得出 | `importlib.import_module("a.b")`、`subprocess.run(["git", …])`、`fetch("/api/v1/x")` | 只认字面量，建边并标 `precision:"B"` |
| **C** | 抽不到 | `getattr`、反射、插件表、配置驱动、模板拼接 | 不建边，记 `blind_spots`，写清位置 |

**C 档比例 > 5% 时，检查器判"图不可用"**，因为这时任何"没有环""没有孤岛"的结论都可能是盲的。

## 视角的失效条件（每条都要能被打掉）

- 空间：接口改名但拓扑不变时，它会误报"结构变好了"。
- 时间：并发/重试会让顺序边失真。
- 运维：容器内端口与宿主端口不一致时，`listens` 会指错。
- 环境：lock 文件与真实解析结果不一致时，`installed` 是假的。
- 演化：commit 合并（squash）会抹掉 `change_touches` 的粒度。
