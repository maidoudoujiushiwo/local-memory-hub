# BGE 混合检索与交接包实测
# BGE retrieval and handoff benchmark

## 方法 / Setup

- 本机使用 `BAAI/bge-small-zh-v1.5` 权重（95,827,648 字节），纯 CPU，向量 512 维。混合组用 BGE 向量排序与 FTS5 词法排序，经 RRF 融合。对照组使用同一个 FTS5 索引实现和打包器。
- 语料固定在 [`1562d31`](https://github.com/maidoudoujiushiwo/local-memory-hub/tree/1562d31e737077bad219878aa4a8accb188b05b3)。五项维护任务共用三份公开文档，项目接手使用仓库的三份虚构笔记。两组各用隔离 SQLite，通过 MCP stdio 调用 `memory_compile_pack`，均为 `token_budget=1500`、`use_local_model=false`。混合组在查询前预建向量索引。
- 对每项预设原文行，先查它是否进入打包器候选（最多八条），再核对它是否出现在渲染后的 Markdown 中。逐行验证每段引文的位置和文字。只有来源路径和行号的条目不计入原文证据。

The test compares FTS5 with BGE + FTS5 + RRF using the same documents, questions, and MCP pack settings. The scores track the predefined source lines in retrieval candidates and in the rendered pack. Each displayed excerpt is checked against the original file at the pinned commit.

## 六项任务 / Six tasks

### 1. 客户端接入 / Connect a new MCP client

> 新同事要把本仓库接到一个支持 MCP 的编辑器。
> 1. 服务用什么通信方式，谁启动 MCP 进程？
> 2. 仓库没给显式配置路径时，先找哪个配置文件，找不到再用哪个？
> 3. 要切到一份指定的配置，启动参数加什么？
> 4. 只运行 stdio 服务脚本且没有客户端时，进程会做什么？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| UTF-8 stdio，客户端启动 | [mcp_setup.md L4](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L4) / [mcp_setup.md L8](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L8) | ✓ | ✓ |
| 先找仓库根目录 config.json，否则 config.example.json | [mcp_setup.md L30](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L30) / [mcp_setup.md L32](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L32) | — | — |
| 加 --config 和配置文件路径 | [mcp_setup.md L30](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L30) / [mcp_setup.md L32](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L32) | — | — |
| 等待 JSON-RPC 输入 | [mcp_setup.md L45](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L45) / [mcp_setup.md L47](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L47) | — | — |

估算 Token / Estimated tokens **1,384 → 1,384**。

### 2. 审核与写入权限 / Review the memory-write boundary

> 我要审核新 AI 客户端的记忆写入权限。
> 1. MCP 提议写入哪个表，候选的初始状态是什么？
> 2. 那个连接上的触发器能直接写长期记忆和任务吗？限制由什么机制实现？
> 3. 谁在哪里批准一条可入库的候选？
> 4. 同一候选重复转待办会得到什么结果，靠什么保证？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 写入 review_items，固定为 pending_review | [architecture.md L22](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L22) / [architecture.md L24](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L24) | ✓ | ✓ |
| 不能写 memories 或 tasks，由独立连接的 SQLite authorizer 限制 | [architecture.md L22](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L22) / [architecture.md L24](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L24) | ✓ | ✓ |
| 人通过本机审核台批准 | [architecture.md L22](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L22) / [architecture.md L24](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L24) | ✓ | ✓ |
| 返回同一任务，由事务和唯一索引保证 | [architecture.md L22](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L22) / [architecture.md L24](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L24) | ✓ | ✓ |

估算 Token / Estimated tokens **1,439 → 1,468**。

### 3. 索引更新和删除 / Check index refresh and deletion

> 我维护了一批本地 Markdown，要确认离线索引更新和删除流程。
> 1. 增量索引先看文件的哪两个属性？
> 2. 再用什么算法校验内容变化？
> 3. 源文件删掉后，来源记录和检索片段分别怎么处理？
> 4. 在内容一样的可用副本里优先引用哪个来源？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 修改时间和大小 | [architecture.md L7](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L7) / [architecture.md L11](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L11) | ✓ | ✓ |
| SHA-256 | [architecture.md L7](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L7) / [architecture.md L11](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L11) | ✓ | ✓ |
| 来源记录软删除，移除检索片段 | [architecture.md L7](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L7) / [architecture.md L11](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L11) | ✓ | ✓ |
| 优先只读来源 | [architecture.md L7](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L7) / [architecture.md L11](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L11) | ✓ | ✓ |

估算 Token / Estimated tokens **1,475 → 1,420**。

### 4. 交接包与发送规则 / Hand off to another AI

> 准备把本地项目交给另一个 AI，要核对交接包的长度和发送规则。
> 1. 交接包默认长度上限是什么，单位按什么计？
> 2. 待办区最多占多少预算、最多带几条任务？
> 3. 默认快路径需要调用生成模型吗？
> 4. 云端交接文本由谁检查和发送？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 1,500 个估算 Token | [architecture.md L9](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L9) / [architecture.md L13](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L13) | ✓ | ✓ |
| 15%，最多 10 条 | [architecture.md L9](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L9) / [architecture.md L13](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L13) | ✓ | ✓ |
| 默认快路径无需生成模型 | [architecture.md L15](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L15) / [architecture.md L17](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L17) | ✓ | ✓ |
| 使用者检查并手动发送 | [architecture.md L15](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L15) / [architecture.md L17](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/architecture.md#L17) | ✓ | ✓ |

估算 Token / Estimated tokens **1,460 → 1,460**。

### 5. 接手示例项目 / Pick up Star Atlas Assistant

> 我接手「星海助手」验收，要根据当前决定和更新记录安排工作。
> 1. 目前确认的离线索引更新方式是什么？
> 2. 完整刷新在哪种情况下才用？
> 3. 更新记录里的下一步要核对什么？
> 4. 自动生成的星图说明是否已经纳入当前范围？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 文件变更后局部更新 | [2026-11-16-版本更新与待确认.md L10](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L10) | ✓ | ✓ |
| 只在初次建索引时 | [2026-11-16-版本更新与待确认.md L12](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L12) | ✓ | ✓ |
| 回放演练标记的两个缺页 | [2026-11-16-版本更新与待确认.md L14](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L14) | ✓ | ✓ |
| 扩展到自动生成的星图说明仍待确认 | [项目资料卡.md L15](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/examples/demo_kb/星海助手/项目资料卡.md#L15) | ✓ | ✓ |

估算 Token / Estimated tokens **793 → 793**。

### 6. 解读早期盲测 / Interpret the prototype evaluation

> 我要复核早期 CPU 盲测，区分最终答案覆盖率和证据检索覆盖率。
> 1. 强制 1.7B 生成的答案覆盖了多少个关键点？
> 2. 基础文档集的混合检索在前八条候选中找到多少个证据关键点？
> 3. 指定文件出现且引用行号有效的来源检查结果是多少？
> 4. 最终回答漏掉的关键点里，有多少已经出现在给模型的摘录中？

| 预定证据 / Expected evidence | 原文 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 41/79 个答案关键点 | [why-not-lora.md L27](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/why-not-lora.md#L27) | ✓ | ✓ |
| 62/79 个证据关键点 | [why-not-lora.md L28](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/why-not-lora.md#L28) | ✓ | ✓ |
| 20/20 | [why-not-lora.md L29](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/why-not-lora.md#L29) | ✓ | ✓ |
| 漏掉的 38 个里有 17 个已在摘录 | [why-not-lora.md L32](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/why-not-lora.md#L32) / [why-not-lora.md L34](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/why-not-lora.md#L34) | ✓ | ✓ |

估算 Token / Estimated tokens **1,451 → 1,451**。

## 三项遗漏证据的补查 / Follow-up on the three misses

| 问题 / Question | 目标行 / Source | FTS5 入包 | BGE 入包 |
| --- | --- | --- | --- |
| 仓库没给显式配置路径时，先找哪个配置文件，找不到再用哪个？ | [mcp_setup.md L30](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L30) / [mcp_setup.md L32](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L32) | — | — |
| 要切到一份指定的配置，启动参数加什么？ | [mcp_setup.md L30](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L30) / [mcp_setup.md L32](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L32) | ✓ | ✓ |
| 只运行 stdio 服务脚本且没有客户端时，进程会做什么？ | [mcp_setup.md L45](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L45) / [mcp_setup.md L47](https://github.com/maidoudoujiushiwo/local-memory-hub/blob/1562d31e737077bad219878aa4a8accb188b05b3/docs/mcp_setup.md#L47) | — | — |
