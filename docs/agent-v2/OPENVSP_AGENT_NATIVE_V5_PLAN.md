# WebVSP Agent-Native 重构与迭代进化实施总计划（v5.0）

> 替代历史规划 `OPENVSP_AGENT_PLATFORM_PLAN_V3.md`。本计划基于业界 Agent-Native 架构共识（Every / Builder.io / Anthropic / Manus / Cognition / Vercel / OpenAI Harness Engineering）与 `agent/.data` 生产运行取证制定，作为当前唯一权威的 Agent 架构与实施活文档。

## 已锁定的核心架构决策

| 决策项 | 最终裁定 | 架构含义 |
| --- | --- | --- |
| **决策 1 · 多物理计算归属** | **彻底迁出至 `aerolib`（CodeAct）** | `sizing / airfoil_2d / loads_weight / stability_dynamics / performance / buildup` 及工程账本读写全部以强类型、带单位后缀的 Python SDK（`aerolib`）在 `run_python` 中直接调用，彻底消灭 43-param 黑盒 JSON 与 60% 失败率。 |
| **决策 2 · Agent 运行时引擎** | **Phase 2 彻底去 LangChain / LangGraph 化** | 移除 `langchain`、`langchain-openai`、`langgraph`、`langgraph-checkpoint-sqlite` 四个依赖与 **937 MB `checkpoints.db`**；用极简事件溯源的自研 Python Agent Loop 直连 Provider API + 复用单一事实源 `agent.db`。 |
| **决策 3 · 工作区存储权威** | **Docker 服务端权威 + 浏览器增量镜像** | Docker 全栈模式下以服务端项目目录为单一权威工作区（浏览器 `/work` 通过带版本号的 delta sync 双向镜像）；纯前端离线 / GitHub Pages 模式无缝使用项目级 IndexedDB。 |
| **决策 4 · 工具面与 Gate 极简主义** | **取消人为教条 Gate，按需极简到 ~6 个原子原语** | 取消工具数/Schema 字节/行数配额门禁、1,013L 静态 AST 预检、删工具冷却、`ask_user` 选项数限制与脆性内部 Mock 单测；只守 4 条真正不可恢复的安全底线。工具面默认收敛到 ~6 个正交原语，完全由实战试驾证据驱动增删。 |
| **决策 5 · 迭代进化模式** | **开发期“用 Agent 调优 Agent”，上线后产品固化** | 不在运行时产品内塞自演化系统；开发期由编码 Agent 亲自驱动 WebVSP Agent 通关 4 阶航空设计课程，解剖真实 Trace/渲染/物理/复开，迭代优化 SDK/Tools/Skills/Prompts/前端协同，达标后冻结发布。 |
| **决策 6 · 代码洁癖底线** | **零遗留弃用代码、零兼容屎山** | 新代码落地同一 Phase 彻底删除旧文件、旧兼容壳、旧死路由与失效测试；严禁新旧双轨长期并存。 |

---

## 一、现状基线取证（2026-12-11，改造前实测）

基于只读审计 `agent/.data`（`agent.db` 40.9 MB + `checkpoints.db` 937 MB + 2,483 artifacts）、`measure_tool_schemas.py`、`pytest` 与全栈代码审计：

| 诊断维度 | 改造前实测基线 | 根因定位 |
| --- | --- | --- |
| **Run 完成率** | `done` **37.9% (11/29)** · **`failed` 44.8% (13/29)**；`step=0` 从未递增 | 6× Provider 连接失败、5× 长运行遇重启、2× `Cannot send a request, as the client has been closed.`（原 `model_factory.py`，已替换为 [provider_client.py](../../agent/backend/app/agent3/provider_client.py)）、1× 429、2× 陷入死循环被强停。 |
| **工具失败率与黑盒 Schema** | 总失败 **17.9%**；`design_ledger` **60.0%**、`vsp_python` **33.4%**、`vsp_edit` **26.2%**、`vsp_analyze` **23.4%**（WASM 端 **38.6%**）；Wire Schema **23,807 B** | 47 操作塞进 10 个黑盒多路复用器；14 个嵌套 Schema 被剥成裸 `object`；Description 与 Schema 矛盾（`content` vs `text`，`candidate_refs` vs `candidate_a/b`）；`script_ref + edits` 精确子串补丁频发 8 连续 `SCRIPT_PATCH_FAILED`。 |
| **上下文腐烂与病态压缩** | 首轮固定 **34.4 KB**；均步 **55,004 prompt tokens**（峰值 **112,405**）；`vsp_analyze` **55.6% 截断**；压缩均耗 **60.0s（峰值 85.7s）** 且撞 **8,192 截断**（杀掉 3 个 Run） | 无非破坏性 Tool Result Clearing；Skills 全量无分页加载（单次 6–13 KB）；分析截断诱发单线程 **75× `artifact_get`**；88K 才触发同一大模型硬重写压缩。 |
| **KV-Cache 破坏与 DB 膨胀** | `checkpoints.db` **937 MB**（仅 27 线程，单线程峰值 **116.6 MB / 397 条**）；housekeeping 回收 `0` 页 | 14 层 LangChain 中间件每轮写 ~6 次全量历史；`_compact_duplicate_tool_calls` 原地改历史、冷却期动态删 `tools` 双重击穿 KV 缓存；`pinned_guard.py` 2-tuple/3-tuple 淘汰 Bug；跨中断失忆。 |
| **执行层冷启与脑裂** | Native 每次调用冷启子进程；`auto` 模式 `vsp_render` 反向走浏览器 WS；WASM Worker **15s 空闲即杀**；12× `ErrnoError 44` | [engine_executor.py](../../agent/backend/app/agent3/engine_executor.py) 脑裂渲染路由；[isolatedSweep.ts](../../web/frontend/src/agent/isolatedSweep.ts) 15s 超时；[pool.ts](../../web/frontend/src/agent/isolated/pool.ts) Python 队头阻塞；双工作区割裂。 |
| **前端状态冲突与静默坏态** | 并发人工改模被静默覆盖 + 自造 `STALE_BASE`；撤回清空检查点；`pinned_parms` 静默截断；死连接不可见 | [liveSync.ts](../../web/frontend/src/agent/liveSync.ts) 绕过 [candidateApply.ts](../../web/frontend/src/agent/candidateApply.ts) 锁；[FloatingActionPill.tsx](../../web/frontend/src/features/viewport/FloatingActionPill.tsx) 绕过 `historyStore`；[browserContext.ts](../../web/frontend/src/agent/workbench/browserContext.ts) 截断安全护栏；`sendTurn` 自踩 `runActive`；`sseConnected` 死状态；`reconnectAgentBridge()` 零调用；`expires_at_ms - Date.now()` 时钟偏移 Bug；SSE 死循环轮询 `?after=0`。 |

---

## 二、目标架构（Clean Agent-Native Architecture）

```mermaid
flowchart TB
  subgraph UI["WebVSP Studio（React + Three.js + FLTK Mirror）"]
    Sync["Unified Transaction Sync<br/>人工改模 / Python 控制台 / Agent 共用同一事务锁与 History"]
    Stream["SSE(lastSeq 断线续传) + /ws/host(15s 心跳 + 显式健康态)"]
    Approval["轻量化护栏（仅拦截破坏性/钉死冲突，展示真实 Diff）"]
  end

  subgraph Harness["自研极简 Agent Harness（纯 Python，零 LangChain，零冗余 Gate）"]
    Loop["agent_loop.py<br/>事件溯源 While Loop · 流式直连 Provider · 离散中断/重启续跑"]
    Ctx["context_assembler.py<br/>稳定静态前缀 · Append-Only · 非破坏性 Tool Result Clearing · 确定性主干压缩"]
    Gov["governance.py<br/>仅保留真实安全边界（PinnedParam / 破坏性操作 / 幂等回执），零动态删工具"]
    Tools["~6 个单层直注册极简原子原语（无黑盒、无配额教条）"]
  end

  subgraph Store["单一事实源（SSOT）"]
    DB["agent.db（消息/事件/运行/审批/账本/审计遥测 — 删除 checkpoints.db）"]
    WS["Unified Project Workspace（/work 脚本、.vsp3、分析产物 + 只读 /skills /priors）"]
  end

  subgraph Exec["双端对等执行引擎（EngineExecutor Port）"]
    Native["Native Sidecar 常驻热进程池（2-4 pre-warmed OpenVSP + OpenMP + 就地渲染 + aerolib）"]
    Wasm["Browser WASM WorkerPool（180s 保活 + 非阻塞队列 + SIMD + liveApiBatch）"]
  end

  subgraph DevLoop["开发期 Agent-Optimizing-Agent 进化闭环（上线后冻结）"]
    Dogfood["编码 Agent 真实驱动 WebVSP Agent 跑 4 阶航空设计课程"]
    Refine["读原始 Trace + 验 .vsp3/物理/渲染图 -> 优化 SDK/Tools/Skills/Prompts + 删冗余 -> 回归验真"]
    Dogfood --> Refine --> Dogfood
  end

  UI <--> Harness
  Harness <--> Store
  Harness --> Exec
  Exec --> WS
  DevLoop -.->|"开发期迭代打磨，达标后冻结上线"| Harness
```

### 核心原子工具面（默认 ~6 原语，完全由实战证据驱动微调）

| # | 原语 | 原子职责 | 取代的冗余旧面 |
| :-: | --- | --- | --- |
| 1 | `run_python` | 在项目工作区执行 `.py` 脚本或短代码，支持双执行环境清晰分工：① **几何建模脚本（`openvsp` / `vspkit`）** 在 `native_worker` 或浏览器 Pyodide WASM 运行；② **多物理与账本脚本（`aerolib`：`aerosandbox` / `NeuralFoil` / `IPOPT` / `SciPy` / `pint` + 经由 `LedgerService` 原子读写账本，保持 `routes/ledger.py` 公开 REST API 不变）** 在后端 Python 沙箱运行（离线 Pages 无后端时按能力降级为轻量化脚本）；两类脚本共享同一 `/work` 产物目录；运行时 `AttributeError`/`TypeError` 自动返回 `difflib` 精确签名建议 | 取消 43-param `design_ledger`、`vsp_compare`、碎片 `vsp_edit`/`vsp_inspect`、75× `artifact_get` |
| 2 | `vsp_analyze` | 声明式单次/并行多模态原生求解（完整保留 `app/primitives.py` 全部 16 项 `NativeAnalysisName` 模态，含 `comp_mass` / `parasite_drag` / `vspaero_sweep` / `vspaero_stability` / `wave_drag` / `blade_element` / `export_cad` / `geometry_check` / `surface_intersection` / `fea_mesh` / `planar_slice` / `projection` / `degen_geom` / `surface_patches` / `degen_geom_mesh` / `eminton_lord`），返回紧凑核心指标 + 完整产物落盘 `/work/analyses/...` | 合并重复输入契约，消除 55.6% 截断 |
| 3 | `vsp_render` | 视图渲染 + 确定性几何/干涉自检，就近路由至持有快照的执行端 | 消除顶层与 `annotations` 双重字段重复 |
| 4 | `fs_read` | 按行号/分页读取 `/work` 文件以及只读 `/skills`、`/priors` 知识文档 | 取消独立 `knowledge` / `workspace(read/list)` / `artifact` 查询 |
| 5 | `fs_write` | 创建/覆写/行范围编辑 `/work` 文件、保存 `.vsp3`、打开/切换 Live 模型、清理恢复 | 取消 23-param `workspace` 与易碎 `script_ref+edits` 补丁 |
| 6 | `ask_user` | 需求存在真实歧义或物理目标冲突时澄清提问（无选项数硬限制） | 取消 `2 <= options <= 3` 教条约束 |

---

## 三、四阶段实施路线图

### Phase 0 · 止血与信任重建
- **0.1 后端致命崩溃、契约与路由修复**：
  - 修复 `httpx.Client` 关闭竞态（取消仅置位 `cancel_token`，绝不在活跃/重试期间关闭共享客户端）；
  - 修复 `model_tools.py` 描述矛盾（`content`→`text`、`candidate_refs`→`candidate_a/b`）、`ledger_loads_weight` validator、`pinned_guard.py` 2-tuple/3-tuple 缓存淘汰 Bug、`agent_context.py` `<manual_model_edits>` 第 2 步消失 Bug、`vsp_analyze` 批处理预算漂移、`a3_runs.step` 永为 0 Bug；
  - 修复 `engine_executor.py` `auto` 模式下 `vsp_render` 优先就地使用 `native_worker` 渲染，避免无谓跨 WS Base64 往返。
- **0.2 前端流式、连接生命周期与时钟偏移修复**：
  - 修复 `agentStore.ts` / `eventDerivation.ts` 中 `sendTurn`/`decideApproval`/`answerQuestion` 自踩 `runActive` 与 `stopRun` 6s 永久锁死 `stopping`；
  - 修复 `agentStream.ts` 断线重连携带最新 `lastSeq` + `EventSource.CLOSED` 指数退避重连（根除 `?after=0` 轮询）；将 `sseConnected` 与 `/ws/host` 15s 心跳接入 `selectStudioState`，真正接通 `reconnectAgentBridge()`；
  - 用相对 `timeout_ms` 取代 `expires_at_ms - Date.now()` 消除时钟偏移瞬时 `HOST_TIMEOUT`。
- **0.3 前端 LiveSync 冲突守卫、撤回完整、上下文优先级、审批透明与 WorkerPool 修复**：
  - `liveSync.ts` 收口至 `candidateApply.ts` 统一事务锁，检测并发人工修改明确提示不静默覆盖，消除自造 `STALE_BASE`；
  - `FloatingActionPill.tsx` 撤回改走 `historyStore.revertCandidateApply()`，不再清空用户检查点；
  - `browserContext.ts` 最高优先级序列化 `pinned_parms` 与 `manual_edit_diff`（绝不静默丢弃），并在 `resumeRun`/`decideApproval`/`answerQuestion` 附带；
  - `RuntimeCards.tsx` 展示 `approval.args` 真实内容并支持 `once`/`thread`/`project` 授权，修复 `question_id` 切换状态残留；
  - `StudioApp.tsx` 切换 Project 时隔离/重置 Live 模型与工作区；
  - `isolatedSweep.ts` / `pool.ts` 将空闲回收 `15s → 180s`、修复 Python 队头阻塞 `break → continue` 扫描、定位并修复 WASM `ErrnoError 44`。

### Phase 1 · `aerolib` CodeAct 迁出 + ~6 原子原语 + 文件化脚本迭代
- **1.1 构建 `aerolib` 多物理 + 账本 Python SDK**（基于现有 `app/engineering/` 运行于后端 Python 沙箱，经由 `LedgerService` 原子读写并保持 `routes/ledger.py` 公开 API 完整不变），显式单位后缀与完整 docstring；删除 `design_ledger` 重物理 Action 与 `agent3/ledger/contracts_physics.py`。
- **1.2 单层直注册极简 ~6 原子原语**：删除 `model_tools.py`（1,025L）双层转接与参数清洗；Skills/Priors 通过只读目录 + `fs_read` 分页访问；合并 `vsp_analyze` 单契约并落盘大数组产物；精简 `vsp_render`；解除 `ask_user` 选项数限制；同步更新 `.github/workflows/agent-regression.yml` 取消过时 Schema 字节硬门禁，并同步维护 `scripts/check-contracts.py` 与 `agent/docs/agent3.md`。
- **1.3 文件化 `run_python` 与智能运行时诊断**：废除 `script_ref + edits` 补丁协议；脚本存 `/work/scripts/*.py` 并保留全部 `/work` 副产物；删除 1,013L `python_preflight.py`，替换为极薄安全/语法检查 + 运行时 `difflib` 精确签名建议。

### Phase 2 · 彻底去 LangChain / LangGraph 化 + 非破坏性 Context Engineering
- **2.1 自研流式 Provider 客户端（`provider_client.py`）**：直连 OpenAI-compatible（含 DeepSeek `reasoning_content` 透传、流式 `tool_calls` 装配、`cancel_token` 即时中断、指数退避重试、`cached_tokens` 记账），预留原生 Anthropic 适配口。
- **2.2 事件溯源单线程 Agent Loop（`agent_loop.py`）**：`agent.db` 新增 `a3_messages` 单一事实源；离散中断/恢复处理 `ask_user` / 审批 / `pinned_guard`；统一 `governance.py` 彻底删除双套熔断器与动态删工具冷却。
- **2.3 非破坏性两级 Context Engineering（`context_assembler.py`）**：稳定静态前缀 + Append-Only 历史 + 尾部 `<workspace_state>`；一级 0ms 非破坏性 Tool Result Clearing（旧大输出折为 ~100B 路径指针，图像 `K=1`）；二级确定性工程主干 + 轻量脉络压缩（`< 8s` / 0 截断）。
- **2.4 彻底清零 LangChain 依赖与 `checkpoints.db`**：从 `pyproject.toml` 移除 4 个包，删除 10 个 LangChain 中间件/适配文件与 `persistence/checkpoints.py`，升级 `bundle_export`/`bundle_import` 并同步刷新 `agent/docs/agent3.md`。

### Phase 3 · 执行底座提速 + 统一项目工作区 + 4 阶实战调优冻结
- **3.1 Native Sidecar 常驻热进程池**：2–4 个预热 OpenVSP 子进程复用 + 定期优雅回收；在 `compose.yaml` 中为 `agent` 与 `vsp-worker` 配置受限只读共享快照临时卷（保持 `vsp-worker` `/app` 只读与无 `agent.db` 隔离）免 Base64 传输。
- **3.2 统一项目工作区（Shared Workspace SSOT）**：Docker 模式服务端项目目录权威 + 前端版本化 delta sync；离线 Pages 模式保留项目级 IndexedDB。
- **3.3 开发期“用 Agent 调优 Agent”4 阶实战打磨**：
  - **Tier 1**：基础参数化建模 + FLTK 人工改模钉死协同 + `ask_user`/审批；
  - **Tier 2**：纯电 / 燃油涡桨 / 跨声速喷气全流程多物理闭环（NeuralFoil→CST / Class II / $V-n$ / 4-DOF 模态）；
  - **Tier 3**：倾转旋翼 eVTOL / 飞翼 BWB / 静不稳定鸭翼超声速修模与视觉自检；
  - **Tier 4**：物理不可行指标反幻觉 / 长对话多候选压缩 / 断连重启续跑与评审包交付。
  - 每轮严格遵循 **L1 SDK 与报错诊断 → L2 Tool Schema/取舍 → L3 Skills/Prompts/Priors → L4 前端协同 → L5 减法审计**，全部达标且 4 条真实底层底线全绿后冻结发布。

---

## 四、取消的教条 Gate 与保留的 4 条底层底线

- **取消的冗余/有害 Gate**：工具数/Schema 字节硬配额门禁（`measure_tool_schemas.py` 降为纯观测统计，同步解除 `.github/workflows/agent-regression.yml` 硬拦截）、1,013L 静态 AST 白名单、重复调用删工具冷却、`ask_user` 2–3 选项硬限制、机械式 `≤ 350 LOC` 一刀切门禁、绑定内部细节的脆性 Mock 单测门禁。
- **永久保留的 4 条真实底线**：
  1. SQLite 迁移安全（`test_safe_migrations.py`）；
  2. WASM 生产构建禁测试宏（`production_guard/run.cmake`）；
  3. 跨语言 ABI、契约与编译（`check-native-modules.mjs`、`audit_live_api.py`、`scripts/check-contracts.py`、前端 `typecheck`/`build`、0 环依赖）；
  4. 真实物理与工程结果（独立 OpenVSP `.vsp3` 复开、物理 V&V、真实 LLM 端到端验真）。

---

## 五、北极星目标与 Batch D 实测对账

| 指标 | 改造前基线 | 冻结上线目标 | Batch D 实测结果（真实 `deepseek-v4.1-flash` + OpenVSP 3.55.0 热池，Tiers 1–4） |
| --- | --- | --- | --- |
| 端到端 Run 完成率 / HITL 与交付 | `37.9%`（`44.8%` 失败） | **`≥ 95%`** | **Tier 3（HITL + 钉死参数漂移）与 Tier 4（多轮 edit→run + STEP 544 KB CAD 导出）100% 一次完成**；Tier 1 / Tier 2 全链路无报错运行（40 步软暂停受控可续跑，`0` 崩溃 / `0` 死循环） |
| 工具首次调用成功率 | `82.1%`（Ledger `40%`, Python `66.6%`） | **`≥ 97%`** | **`94.1%`（111/118，Tier 3 100%，Tier 4 94.7%）**；`DUPLICATE_CALL` 复读归零（`25+ → 0`），较基线提升 `+12.0 pp` |
| 单步均值 Prompt Tokens / KV 命中率 | `55,004` | **`≤ 15,000`**（KV 命中率 `≥ 80%`） | **加权 KV 命中率 `86.6%`**（Tier 2 `92.4%`、Tier 4 `85.8%`、Tier 1 `81.9%`，**已达标**）；单步均值 Prompt Tokens：`19.0k`（Tier 3）–`26.4k`（Tier 4），较基线降 **52%–65%** |
| 上下文压缩耗时 / 截断 | `60.0s` / 高频 8,192 截断 | **`< 5s` / `0%`** | **`8.1s–11.7s` / `0%` 截断**（`83.8k → 805` tokens 与 `83.3k → 681` tokens 完整收口，较基线提速 **5–7×**） |
| Checkpoint / 线程存储 | `937 MB`（`checkpoints.db`） | **`0 MB` (`checkpoints.db` 删除) / `< 1.5 MB/线`** | **`0 MB`（`checkpoints.db` 已彻底移除）/ `0.71 MB/线`**（4 个重型线程合计 `2.83 MB`，**大幅达标**） |
| 后端 `agent3/**/*.py` 代码体量（`wc -l`） | `29,174 LOC`（非空 26,404） | **`≤ 13,000 LOC`**（零 LangChain / 零死代码） | **零 LangChain / 零已知死代码**：顶层 v5 引擎与平台子系统共 `11,226 LOC`（其中核心 v5 Harness `native_loop`/`context_assembler`/`provider_client`/`governance`/`toolset_v5`/`fs_tools`/`engineering_python`/`_eng_worker` 仅 `~5.4k LOC`）；含 `design/`(`6,284`) + `routes/`(`2,424`) + `ledger/`(`2,356`) + `persistence/`(`1,637`) + `analysis/`(`514`) 全目录合计 **`24,441 LOC`**（因保留公共 REST 证据/账本/审评/KB 接口与新增独立子进程隔离沙箱 `_eng_worker.py`） |

> 架构备注：Phase 3.1 最终采用 **Warm Worker Pool（2 常驻进程，热启 `21–48 ms`）+ `native_worker` 内置 1 GiB SHA-256 内容寻址 LRU 快照缓存** 替代容器间共享 bind 卷，在不降低重复快照传输效率的前提下，严格维持了 `vsp-worker` 与 `agent` 间零共享写权限的容器隔离边界。

---

## 六、执行进度与新发现追踪日志（Living Tracker）

> 每完成一个子任务均经独立 Subagent Review 后更新此表；若执行过程中发现新根因或新删减机会，同步回写本计划。

| 阶段 / 子任务 | 状态 | 改动摘要 & 删除清单 | Review 结论 | 新发现 / 计划修正 |
| --- | --- | --- | --- | --- |
| **Doc · 落盘 v5 计划 & 清理旧计划** | `done` | 新增本文件，删除 `OPENVSP_AGENT_PLATFORM_PLAN_V3.md`，更新 `AGENTS.md`、`agent/docs/agent3.md`、`deploy/docker/README.md` 链接；`check-doc-links.py` 51 文件 0 断链 | **PASS（经补齐 `aerolib` 执行域、16 模态、CI 门禁与 LOC 口径后）** | 明确 `aerolib` 跑后端 Python 沙箱、`native_worker` 保持无 DB 隔离；`scripts/check-contracts.py` 纳入 Phase 1–2 同步维护；发现 `ledger_loads_weight` 有意 `validator=None` 以支持无翼构型 profile 继承（Phase 0 不破坏，Phase 1 直接整体迁至 `aerolib`）。 |
| **Phase 0.1 · 后端崩溃、契约与路由修复** | `done` | 修复 `model_factory.py`/`graph_factory.py`/`runs.py` 取消后 `httpx.Client` 重试崩溃；修复 `model_tools.py` `write_text`/`vsp_compare` 描述矛盾；修复 `pinned_guard.py` 按 `cand_ref` 淘汰 `python_code_runs`/`python_code_produced`（覆盖 `code` 与 `script_ref+edits` 及默认 `"blank"`）；修复 `agent_context.py` 多步保留 `<manual_model_edits>`；删除 `engine_executor.py` `auto` 模式浏览器优先渲染脑裂路由与死函数 `_has_browser`（净删 28 行）；修复 `analysis_tool.py` 批处理 `analysis_launches`/`analysis_usage_verified` 记账；修复 `a3_runs.step` 递增；补齐 `websocket_host.py` 相对 `timeout_ms` 与 `host_ws.py` `ping`/`pong` + `send_lock` | **PASS（经 Subagent Review 查出并修复 5 项边界问题：`script_ref+edits` 淘汰、partial failure 预算绕过、死函数 `_has_browser`、`closing()` 关连接、`send_lock` 并发保护；103 backend + 31 V&V + ruff + cycle check 全绿）** | 证实 `Cannot send a request, as the client has been closed.` 真因：`cancel_run` 关闭连接后 `ModelRetryMiddleware` 未检查 `cancel_token` 对 `APIConnectionError` 进行 1s 退避重试，二次请求撞上已关闭 client 抛 `RuntimeError`。 |
| **Phase 0.2 · 前端流式、WS 与时钟偏移修复** | `done` | 修复 `agentStore.ts` 乐观 `runActive` 保留（覆盖 `task_suspended` 与未决中断）；修复 `agentStream.ts` 断线按 `lastSeq` 指数退避重连（根除 `?after=0` 轮询与 `EventSource.CLOSED` 假死）+ 多轮带代次校验 `scheduleStopReconcile` + 清理草稿缓冲；为 `bridge.ts` 增加 15s 心跳、半开 TCP 立即脱落重连、相对 `timeout_ms` 截止与 `<StrictMode>` 安全清理；接入 `bridgeConnected`/`sseConnected` 至 `selectStudioState.ts` 与 `StudioApp.tsx`，重连按钮接通 `reconnectAgentBridge()` + `clearError()` | **PASS（经 Subagent Review 查出并修复 6 项竞态：`<StrictMode>` 双挂清理 clobber `bridgeConnected`、60s 空闲重连全量拉取竞态、`stopReconcileGen` 失效防护、半开 TCP 握手挂起、草稿残留与 `task_suspended`；`typecheck`/`check:cycles`/`lint`/`test`/`build` 全绿）** | — |
| **Phase 0.3 · LiveSync、撤回、审批与 WorkerPool 修复** | `done` | `liveSync.ts` 接入 `candidateApply.ts` 共享事务锁，在锁内检测 `previewDiff`/`baselineRev`/`existingUndo` 并发人工编辑，冲突时释放锁后再 `previewProjectCandidate` 不静默覆盖，并独立捕获 `loadTree()` 异常与 `syncManualBaseline()`；`FloatingActionPill.tsx` 撤回改走 `historyStore.revertCandidateApply()` 并显式提示冲突错误；`browserContext.ts` 最高优先级序列化 `pinned_parms`/`manual_edit_diff`，前后端同步扩充 `UiContext` 至 7680/8192 B；`RuntimeCards.tsx` 按 ID 隔离问题/拒绝草稿、展示审批参数与 `thread` 级授权、`OUTCOME_UNKNOWN` 显示详情；`StudioApp.tsx` + `projectBundleClient.ts` 串行化切换项目重置 Live 模型且不覆盖刚导入的 bundle；Isolated WorkerPool 空闲提至 180s、消除 Python 队头阻塞、守卫 Emscripten FS `ErrnoError 44` | **PASS（经 Subagent Review 查出并修复 7 项问题：bundle 导入被重置、切换项目竞态、3072 B 422 风险、锁内调 `previewProjectCandidate`、180ms `previewDiff` 盲区、`loadTree()` 未捕获、撤回错误吞掉；全套前端检查/单测/构建 + `check-contracts` 全绿）** | 发现并修复 `importProjectBundle` 先恢复模型再 `selectProject` 与项目切换自动 `newFile()` 的顺序冲突；新增 `useLiveSyncStore.markImportedProject/consumeImportedProject` 保护导入模型。 |
| **Phase 1 · `aerolib` + ~6 原子原语 + 文件化 `run_python`** | `done` | 新增 `app/engineering/aerolib.py`（纯公开代理 + Sutherland 黏度/`re_per_m` + 完整概念物理与 `ledger`/`artifacts` 句柄）、`app/agent3/engineering_python.py`（白名单沙箱、私有属性/逃逸阻断、64 KB 有界输出、60s 守护超时）、`app/agent3/fs_tools.py`（`/work` + `/skills` + `/priors` + `/docs/api/{aerolib,vspkit,components}` + 行号分页 + 原子写入与 `workspace_saved_vsp3` 持久化）、`app/agent3/toolset_v5.py`（单层 6 原语：`run_python`/`vsp_analyze`/`vsp_render`/`fs_read`/`fs_write`/`ask_user`，零 `$defs`/`prefixItems`，10,834 B）；`design/python_tool.py` 用极简 `ast.parse` 替换 1,013L `python_preflight.py` 并支持无旧注册表 `snapshot_ref='live'` | **PASS（经两轮 Subagent Review 查出并修复 20+ 项真实缺陷：`SweepSpec` 误导入、浏览器分页 >200 行截断/行拆重、两处沙箱逃逸 `from json import __builtins__` & `operator.attrgetter`、`server_work_root` 路径、`skill_parser` `body` 键、`inspect_python_api` 签名、`ApplyCandidate` + `replacement_base_ref`、`AnalyzeInput` 选项映射与 `ScopeError` 结构化保留）** | 证实浏览器的 `textWindow()` 对 >200 行文件返回 `truncated: false, next_line: 201`，必须在 `fs_tools.py` 按 `next_line` 翻页并在 `truncated=true` 时裁掉半行尾巴。 |
| **Phase 2 · 彻底去 LangChain 化 + 非破坏性 Context** | `done` | 新增 `a3_messages` 表与 CRUD、`provider_client.py`（原生 `openai.OpenAI` + `_CancelTransport` + DeepSeek `reasoning_content` + `reasoning_tokens`/`cached_tokens`）、`context_assembler.py`（2 KB 不可变 `SYSTEM_PROMPT` + 严格角色交替无连续 `user` + Level-1 非破坏性清理 + Level-2 工程摘要压缩 + `installed_components`/`browser_context` 防注入转义）、`governance.py`（3 态策略 `allow/ask/deny` + 动作级 grant 隔离 + 基于 `DesignTools.inspect_candidate` 的真实 `pinned_parms` 漂移检测）、`native_loop.py`（事件溯源主循环，审批/提问/锁定参数全可跨重启恢复）；切换 `bootstrap.py`/`runs.py`/`routes/threads.py`/`projects.py`/`maintenance.py`/`bundle_{export,import}`/`project_bundle.py`/前端 `agentSideEffects`/`DeliverableStrip`/`projectConversationTurns`；**整批删除 23 个 LangChain/LangGraph/双层遗留模块、4 个过时 Mock 单测与 29 个冗余依赖包**，`app/` 内 `langchain/langgraph` 归零；解除 CI `measure_tool_schemas.py` 硬门禁 | **PASS（Phase 2.1 Subagent Review 修复 17 项协议/状态机/治理缺陷；Phase 2.2 Subagent Review 查出并修复 7 项：`bundle_import` 重映射 `a3_messages.content` & `raw_arguments` + 排序、`skill_parser` 允许 v5 工具名、`resume()` 补齐 `active_tool_call`、`/docs/api/components` 改走 `query`、`validation.py` 适配 `fs_write:save_candidate`、`projects.py` 永久删除清理整个项目目录、`vspkit.py` ruff `I001`；88 backend + 22 frontend + 全仓 ruff/cycles/contracts/doc-links 全绿）** | 证实 `bundle_import` 导入 v5 会话时必须同步重映射 `a3_messages.content`（工具 JSON 内含 artifact ID）与 `tool_calls_json[*].raw_arguments`，否则导入后的新会话会产生 `DESIGN_NOT_FOUND`。 |
| **Phase 3.1 · Native OpenVSP 常驻热进程池** | `done` | 新增 `agent/native_worker/worker_pool.py`（`WarmWorkerPool` 预热 2 个独立 POSIX 会话 `--daemon` 进程，超时/断连 `os.killpg(SIGKILL)`，超 50 作业 / 1536 MiB RSS / 任意 `python` 作业后优雅回收并异步补热）；升级 `vsp_runner.py`（先独占 `proto_fd = os.dup(1)` 并静默 fd 1/2 再导入 `vspkit`、`libc.fflush(None)` 防 C++ stdio 串流、`_reset_vsp_state()` 清空模型/结果并排空 `ErrorMgrSingleton.PopLastError()` + 重置 `tempfile.tempdir`）、`ops_model.py`（将组件暂存与猴子补丁纳入外层 `try/finally` 并保留结构化 staging 错误码）、`config.py`（透传 `WEBVSP_NATIVE_RUNS_DIR`）、`server.py`（lifespan 预热与关闭、`/healthz` 热池指标、结构化错误不泄 HTTP 500）；真实 OpenVSP 3.55.0 实测 `blank_base` **21.4 ms**、`candidate_inspect` **47.7 ms**（较冷启提速 ~16×） | **PASS（经两轮 Subagent Review 查出并修复 11 项缺陷：`python` 作业回收、`tempfile.tempdir` 缓存已删目录、`PopLastError()` 排空、`stdin.drain()` 超时/断连与陈旧 worker 强制冷启重试、`libc.fflush(None)`、孤儿进程清理、staging 错误码保留；`test_governance_native_worker.py` 11/11 + ruff + cycle 全绿）** | 证实 OpenVSP `ClearVSPModel()` 仅清标志位不弹出错误栈，热复用必须显式循环调用 `ErrorMgrSingleton.getInstance().PopLastError()`；且 Python `tempfile.tempdir` 会缓存首作业 `TMPDIR`，必须在每作业切换时同步更新。 |
| **Phase 3.2 · 统一项目工作区（Docker 服务端权威）** | `done` | 新增 `app/api/routers/workspace_files.py`（`GET /workspace` 含 `truncated` 标记、`GET`/`PUT` 流式有界 32 MiB + `run_in_threadpool`、`POST /mkdir`、`POST /rename`、支持文件与目录的 `DELETE /file`、全路径穿越/符号链接/409 冲突防护）；精简 `fs_tools.py` 与 `toolset_v5.py` 以 `server_work_root` 为唯一 `/work` 权威，`open_model` 先校验 `.vsp3` 并检查浏览器镜像失败；前端 `workspaceFs.ts`/`wasmEngine.ts` 新增零上行依赖的 `registerWorkspaceMutationHook` + `runWithoutWorkspaceSyncHook` 回环抑制，`liveSync.ts` 实现双向同步、`wsSyncGen` 切换竞态防护、项目切换按文件/目录类型清理陈旧浏览器 `/work` 与重置 `root`、修复无关 `.vsp3` 同步误清 Live 模型关联；`workspaceBridge.ts` 放宽至 32 MiB 并抑制回推；`projectBundleClient.ts` 导入时抑制旧项目回写 | **PASS（经两轮 Subagent Review 查出并修复 7 项阻塞缺陷：无界 `request.body()` OOM、事件循环阻塞 I/O、切换项目残留 Project A 文件与 `file`/`dir` 类型碰撞、单向同步缺口、`open_model` 吞失败与 8 MiB 错配、无关 `.vsp3` 清模型关联、bundle 导入写入旧项目；全套前后端检查/单测/构建全绿）** | — |
| **Phase 3.3 · 内置 Skills v5 对齐 + 开发期实战试驾调优闭环** | `done` | 全面升级 4 套内置 `agent/skills/*/SKILL.md` 及全部 `references/*.md` 至 v5 6 原语体系（清零全部旧 `design_ledger`/`vsp_python`/`vsp_inspect`/`vsp_edit`/`knowledge`/`annotations={}` 残留）；在隔离临时 `WEBVSP_AGENT_HOME` + 真实 OpenVSP 3.55.0 热池 + 真实 Provider（`deepseek-v4.1-flash`）完成 6 轮 Tier 1 电动长航时侦察无人机端到端闭环试驾与迭代调优，产出并实机复开 572 KB `/work/recon_uav_v1.vsp3`（9 几何体齐全、Ledger v7 闭合、`comp_mass` + `parasite_drag` + `vspaero_sweep` + `vspaero_stability` + 4-DOF 模态特征值齐全、如实披露粗残差与螺旋发散）；落地 6 项实证优化：① `context_assembler.py` 将 Level-1 折叠延后至 55% 窗口阈值，**KV 缓存命中率从 35% 跃升至 84.1%（稳态 98%–100%）**；② `aerolib.py` 补齐 `atmosphere(..., chord_m)`、重构 `mission_closure` 同时兼容原生 `buildup` 与概念参数、内置全字段可执行 `_HELP_RECIPES`；③ `fs_tools.py` 精简 `/docs/api/vspkit` 为单行摘要、默认 `line_count=200`、为 `fs_write(action="edit")` 增加 `old_text` 精确替换（实测编辑语法错归零）；④ `engineering_python.py` 报错附带精确源码行与复数幂提示；⑤ `reasoning.py` 调整 `DEFAULT_TEMPERATURE=0.2` 并在 `native_loop.py` 以按轮次集合去重 `DUPLICATE_CALL` + 临时升温打破低熵复读吸引子（零角色交替破坏）；⑥ 清理 `python_tool.py` 残余 v4 提示 | **PASS（经 Subagent Review 查出并修复 6 项缺陷：`mission_closure` 传参/字段错配、ephemeral 反思轮破坏严格角色交替、`ok=True` `summary` 误报重复、并行批次绕过 `last_call_sig`、`model_size` 无效文档与残余 v4 skill/hint 字符串；全仓 CI `ruff` / `pytest` 88 passed / `check-python-cycles` 0 错 / `check-contracts` / `check-doc-links` 0 断链 / 前端 `typecheck`+`check:cycles`+`check:i18n`+`lint`+22 vitest+`vite build` 全绿）** | ① 实测证实无条件执行 Level-1 工具折叠会在第 4 步原地改写前缀、持续击穿 KV 缓存；按 55% 窗口延迟触发后稳态命中率达 98%–100%。② 实测证实 `temperature=0.0` + `reasoning_effort=none` 易触发 Transformer 逐字复制吸引子；改用 `0.2` + 逐轮 `DUPLICATE_CALL` 拦截 + 冲突时临时升温即可在不破坏严格角色交替的前提下稳定脱困。③ 实测证实 `fs_write(action="edit")` 引入 `old_text` 精确匹配后彻底消除行号偏移导致的 `PYTHON_SYNTAX_ERROR`。 |
| **Post-Audit · Batch A/B/C 深度对抗审查与全面加固** | `done` | **Batch A（运行时/治理/同步/可观测 P0+P1）**：修复 `native_loop.py`（32K 预算 + 结构化 JSON 截断与 `vsp_analyze` 批处理瘦身、pinned-parm KV receipt 持久化与拒绝清理、旧 v4 线程 `iter_hydration_events` 兼容还原、`max_steps` 累计步数与 Paused 任务流、`active_audit_sink` 与异常 `model_step`）、`context_assembler.py`（`_vision_enabled` + 历史图附件容错、Ledger 真实表字段对齐、`<workspace_state>` 冻结入 `user`/`summary` 元数据保 KV 前缀不变、渲染图仅紧邻步回注、8 步量化 Level-1 折叠、CJK token 估算）、`governance.py`/`task_state.py`/`provider_client.py`（`a3retry`、usage 记账、`o1/o3/o4` `reasoning_effort`）/`trace.py`/`spec_evaluator.py`、`liveSync.ts`（非破坏性同项目重载同步、链式 `AbortController` `flushWorkspaceSync`、`sendTurn` 前强制落盘、目录删除/重命名前缀清理）与 `candidateApply.ts`↔`historyStore.ts` 解耦钩子；**Batch B（LLM 易用性/Agent-Native 对等性/热池/前端 UX）**：`engineering_python.py` 默认纯 Python 走 `engineering` 并拦混用、`aerolib.py` 跨函数别名归一化与原子 `artifacts.save_to_work`、`fs_tools.py` 挂载 `/knowledge` 虚拟目录 + 目录递归 grep + 原子 `rename`/目录 `delete`、`toolset_v5.py` 全原语统一支持 `/work/*.vsp3`/`"live"` + `render_options` + `export_format` 自动推导、`worker_pool.py` 1024 MiB RSS 上限 + `TemporaryFile` 防管道死锁 + 并发补热上限 + 单一总超时 + 复用死进程洁净重试、`/api/health` 透出热池指标、前端 CAD 下载/自动重载嵌套脚本/全 16 分析与 v5 工具 i18n；**Batch C（v4 死代码与旧工具提示清理）**：删除 `coerce.py`/`vision_tools.py`/`design/{comparison,evidence_comparison,live_inspection_format}.py` 5 个死文件，大幅瘦身 11 个设计/运行时模块（`agent3/**/*.py` 降至 **23,678 LOC**），清零后端/`native_worker`/前端 `isolated/` 内全部残留 v4 工具名提示 | **3/3 独立对抗 Subagent Review 全部 PASS**（Batch A 发现并修毕 13 项，Batch B 发现并修毕 13 项，Batch C 发现并修毕 3 项；全仓 `ruff` / `pytest` 88 passed / `check-python-cycles` 206 模块 0 错 / `check-contracts` / `check-doc-links` 51 文件 0 断链 / 前端 `typecheck`+`check:cycles`+`check:i18n` 1027 键+`lint` 0 告警+22 vitest+`vite build` 全绿） | ① 实证 `context_assembler` 将 `<workspace_state>` 按回合冻结进宿主消息元数据（并兼容压实后的 `summary` 宿主行）可在跨步与多轮对话间维持字节级一致 KV 前缀。② 实证 `WarmWorkerPool` 必须用 `TemporaryFile` 接启动 stderr 并在 `_lock` 下计入 `_spawning` 才能杜绝高并发下的 64 KiB 管道死锁与补热风暴。③ 确认 `analysis_comparators.py` 与 `sweep_comparison.py` 仍被公共只读 REST 证据接口（`evidence.py` / `analysis_codecs.py`）依赖，予以保留以守住公共 API 契约。 |
| **Post-Audit · Batch D 终审收口 + 真实 LLM Tiers 1–4 演进实测** | `done` | **后端安全/治理/循环/上下文收口**：重写 `engineering_python.py` + 新增 `_eng_worker.py` 为**独立子进程隔离沙箱**（`python -I` 按路径启动、零敏感环境变量、非阻塞 JSON-RPC 代理 `aerolib`/`ledger`/`artifacts`、AST+审计钩子+`RLIMIT_CPU/FSIZE`+`killpg(SIGKILL)`、封堵帧遍历/`string.Formatter`/`numpy.ctypeslib`/`ctypes.dlsym`/`casadi` 文件 I/O 逃逸，并执行 `workspace_write` 策略与 `.vsp3` 文本写入防护）；补齐 `fs_write:rename` 权限与全路径 `workspace_write` 治理；`pinned_parms` 漂移检测改用分页 `InspectCandidate(limit=50)` + `blank` 重建 `geom_name` 映射 + `GEOMETRY_NOT_FOUND:` 识别与 `DELETED_OR_REPLACED` 标定；打通 `/questions/{id}/answer`、`/threads/{id}/resume`、`/approvals/{id}` 持久化刷新 `ui_context` 并在 `resume()` 与 dangling 工具恢复路径补齐 pinned drift 检查；修复 `maybe_compact_history` 仅在 `cutoff_idx` 推进时缩放估算值防二次折算、跳过通用 `/resume` 续跑语保留真实任务；`workspace_files.py` 补齐 32 MiB 下载检查、隐藏 `.blueprints`、自重命名幂等 200、递归删除符号链接检查与 `PUT` 返回 `mtime_ms`；**前端 LiveSync/Apply/HITL/UX 收口**：`liveSync.ts` 引入无时钟偏移 3-way `localStorage` manifest、`Promise<boolean>` 失败追踪与 `readonlyConflict` 提示、目录改名增量子树拉取、`cancelPendingCandidateLiveSync()` 独立取消；`candidateApply.ts` 串行化 `txChain` 消除并发锁假失败，`engineeringBridge.ts` 在事务内 `open_model` 并清旧状态；`relayStore`/`agentSideEffects` 同步已批准 pinned 冲突重绑/解钉并消除审批基线竞态；`FloatingActionPill` 与 `DeliverableStrip` 补齐人读标签、`.dat/.inp/.bdf/.nas` 下载与服务端回退；**残余死代码与文档清零**：删除 `vision_gate.py`、`ops_edit_helpers.py` 与 `ops_model.py`/`task_state.py`/`tools.py` 等残余死路径，同步更新 `agent3.md`/`map.md`/`deploy/docker/README.md`/`agent-real-llm-e2e-suite.md`；**隔离 Docker 真实 LLM Tiers 1–4 实测与演进**：修复 `FsWriteInput` `new_text` 别名、`hashlib` 白名单、`ledger`/`artifacts` `.help()` 与 `DesignSpec` 精确示例、超声速翼型提示、以及 `native_loop.py` 渐进式 `dup_streak` 升温（`0.65 → 0.9` 不提前重置）与变更成功清去重集，实现 4 阶总计 `111/118 = 94.1%` 工具成功率、`0` `DUPLICATE_CALL`、`86.6%` 加权 KV 命中率、`0.71 MB/线` 存储 | **2/2 独立对抗 Subagent Review 全部 PASS**（Batch D Frontend Reviewer 复审修复 4 项后 PASS；Batch D Backend Reviewer 复审修复 5 P0 + 4 P1 后 PASS；隔离 Docker 真实 LLM Tiers 1–4 演进验证全部生效；全仓前后端 CI 门禁全绿） | ① 实证 `engineering_python` 必须运行于独立 `-I` 子进程 + `sys.addaudithook` + `os.killpg`，才能从根源封死 `in-process exec()` 的帧遍历/C 扩展逃逸与无限循环线程泄漏。② 实证在 `dup_streak` 期间保持渐进升温并在任意写入/建模成功后清空 `prev_turn_sigs`，可将长链路 `DUPLICATE_CALL` 从 25+ 彻底降至 **0**。③ 实证浏览器 `liveSync` 与服务端间不能直接比较客户端与容器墙钟 `mtime`，必须以 `localStorage` 3-way `(localFp, serverMtime, size)` manifest 判定变更方向。 |
| **Post-Batch D · 5 场景真实业务自迭代进化（Rounds 1–8）** | `done` | 在隔离 Docker 栈（`deepseek-v4.1-flash` + OpenVSP 3.55.0 热池 + 视觉渲染自检）构建 5 类真实飞行器概念设计业务场景（S1 模糊需求高原货运无人机协同、S2 物理不可行 eVTOL 反幻觉权衡、S3 既有教练机诊断/锁定翼展改模/STEP 交付、S4 超声速 M=1.6 面积律验证机、S5 电动长航时侦察无人机闭环），迭代 8 轮并落地 10 项底层根因修复：① `native_loop.py` 规范化 8 轮滑动窗去重（剥离 `label`/`decision_note`）+ 仅针对成功调用的近重复工程脚本防空转（`SPIN_DETECTED`，不误杀报错重试）+ `frequency_penalty`/`presence_penalty` 渐进破圈 + KV 缓存无损步数节奏提示（`_step_pacing_note`）+ `vsp_analyze` 批处理瘦身（去冗余 `products`/`effective_setup`）；② `analysis_summary.py` 为 `parasite_drag` 摘要补充前 12 位部件阻力分解（`components: [{name, cd0, ff, swet}]`）；③ `context_assembler.py` Level-2 压实确定性保真最新 `candidate_ref`/`evidence_map`/关键指标防压实失忆 + `SYSTEM_PROMPT` 注入模糊澄清/不可行快判/视觉自检与总师报告规范；④ `aerolib.py` + `engineering_python.py` + `_eng_worker.py` 补全全部 10 项精确返回键与防重复计重 `ledger.update` 契约、RPC 代理透传真实 `__doc__`、NumPy 2.x `np.trapezoid` 提示；⑤ `vspkit_catalog.py` 修复 `add_s_duct_inlet` `STACK` 增量 `ZDelta` 累加畸变、`vspkit_core.py` `_unwrap_geom_id` 兼容唯一几何名解析、`vspkit_components.py` `add_flow_duct` BOR 兼容 `length` 别名；⑥ `python_tool.py` 扩充紧凑预算至 `22 KB`（保留 `8 KB` `stdout`），`toolset_v5.py` 校验 `oml_set`/`lifting_set`/`mass_set` 整型契约，`config.py` 默认 `WEBVSP_AGENT_MAX_STEPS=50` | **独立对抗 Subagent Review PASS + 全仓前后端 CI 全绿**（S1 `idle` 触发 `ask_user` 并交付 600 KB 洁净模型与总师报告；S2 `idle` 5 步 100% 精准证伪并给 3 条量化替代路线；S3 诊断报告 + 拦截并修正锁定翼展漂移 + 交付 `trainer_v2.vsp3`；S4 `idle` 95.4% KV 命中、贴体 S 弯进气道 + 5 路并行 1.16s + M=1.6 VSPAERO 无效解零幻觉披露 + 交付 `ss_demo_v1.vsp3`；S5 `idle` 91.5% KV 命中 + 4,793 字诚实闭合审计） | ① 实证 `vspkit_catalog.py` `add_s_duct_inlet` 此前向 OpenVSP `STACK` 传入绝对偏移而非增量 `ZDelta`，导致腹部进气道向下累加畸变 7 倍；改增量后渲染完全贴合机身。② 实证在非思考低熵模型上绝不能用 `tool_choice="none"` 破圈（DeepSeek 会泄露原生 DSML XML 标签），而应以 `frequency_penalty`/`presence_penalty` + 步数节奏提示（`_step_pacing_note`）实现无损收口。③ 实证在 `vsp_analyze` 摘要内直接透出 `parasite_drag` 分部件 `CD0` 与 `FF` 可立即消除 3–5 步原始产物探查。 |
