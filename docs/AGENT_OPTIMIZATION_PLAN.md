# WebVSP 飞行器概念设计 Agent 深度优化与 LangSmith 评估计划

> **当前基线**：提交 `40df263f`（`main`）  
> **技术栈实测版本**：`langchain 1.5.2` · `langchain-core 1.8.4` · `langchain-openai 1.8.5` · `langgraph 1.2.24` · `langsmith 0.16.0`  
> **定位说明**：D1–D5 已于 2026-11-29 按推荐方案批准；执行状态与证据见 [执行记录](AGENT_OPTIMIZATION_PROGRESS.md)。

---

## 一、现状深度诊断（基于源码实测 + LangChain v1.5 官方最佳实践对照）

通过全面检查 [langchain_engine.py](../agent/backend/app/agent3/langchain_engine.py)、[agent_context.py](../agent/backend/app/agent3/agent_context.py)、[task_middleware.py](../agent/backend/app/agent3/task_middleware.py)、[progress_guard.py](../agent/backend/app/agent3/progress_guard.py)、47 个绑定工具和 9 个内置 Skill，结合 LangChain v1.x 的 Context Engineering / Middleware / Progressive Disclosure / LangSmith Evaluation 规范，识别出 **7 个核心瓶颈**：

| 维度 | 当前实测现状与根因 | 对概念设计体验与效果的影响 |
|---|---|---|
| **1. 工具 Schema 严重膨胀** | 浏览器绑定模式下一次性向每次 LLM 调用注入 **47 个工具 / 73,694 字符（约 18,400+ tokens）**；仅 `design_candidate_create`（12,955 chars）和 `design_component_edit`（13,213 chars）就重复塞入两份几乎相同的 13 种 operation schema（占 26 KB）。`_PHASE_TOOLS` 仅隐藏 2 个工具。 | 每次请求固定开销极高、延迟大、严重稀释模型选择工具的注意力，导致简单查询慢、复杂任务易选错工具或填错参数。 |
| **2. LangSmith 观测几乎裸奔** | 后端代码 **0 处**使用 `langsmith` / `@traceable` / `metadata` / `tags` / `run_name`。`agent.stream()` 的 `config` 仅传了 `{"configurable": {"thread_id": ...}}`；浏览器 WebSocket RPC（`browser_call`）和异步 `TaskRunner`（`isolated_jobs.py`）未建子 span、未透传 trace context；跨中断恢复与 8 批次循环割裂。 | LangSmith 中无法按 Thread 聚合统计、无法区分实验版本/模型/用例、完全看不见浏览器 WASM 与 VSPAERO 耗时黑盒，无法对账 `a3_run_audit`。 |
| **3. 提示词偏“防御补丁”、上下文管理粗糙** | [AGENT_PROMPT](../agent/backend/app/agent3/agent_context.py) 充斥审计补丁式禁令（如 `design_binding.role`、`durable SHA-256`），缺少飞行器概念设计的正交工程方法论；[ProgressGuard](../agent/backend/app/agent3/progress_guard.py) 存在隐蔽 Bug：对 list 结构的 `system_message.content` 执行 `str(base) + guidance` 会把 Python list repr 发给模型；工具输出超 16KB 时直接切片破坏 JSON；缺少 `ContextEditingMiddleware`（`ClearToolUsesEdit`）先清理过期大观察再触发 `SummarizationMiddleware`。 | 模型像“怕犯错的审计员”而非“懂飞机设计的总师助手”；多轮探索上下文快速膨胀且容易丢失关键几何/气动参数；触发防卡死提示时系统提示词格式损坏。 |
| **4. Skills 泛化不足、学科缺口明显** | `sizing.estimate` 死锁在单一经验 profile `small_prop_fixed_wing_v1`（≤25 kg 海平面螺旋桨固定翼）；`wing-sizing-check` / `mass-budget-check` 写死小型电动 UAV 阈值；缺少**约束分析（Matching Plot）**、**静稳定性与配平**、**翼型选型与气动权衡**、**多构型 OpenVSP 建模配方（常规/飞翼/鸭式/双尾撑/多发客机）**；4 个泛化元方法 Skill（`capability-discovery` 等）重叠度高；中英混杂。 | 遇到客机、长航时 UAV、飞翼、鸭式、喷气/涡桨或跨声速任务时判据失配甚至误导；模型常多花 1–2 轮加载空泛原则却缺少实用工程公式和 OpenVSP 建模套路。 |
| **5. 概念设计关键计算与几何查询工具缺失** | 缺少通用的**约束分析工具**、**多机型重量/航程闭合工具**、**纵横向静稳定性与配平工具（基于 VSPAERO $C_{L\alpha}/C_{m\alpha}$ 算中性点与静裕度）**、以及免审批的 **OpenVSP 原生 `CompGeom`（湿面积/体积）与 `MassProps`（重心/惯量）工具**。 | 设计师做基本概念设计闭环时被迫退回 `python.run`，频繁触发审批弹窗且脚本易出错，难以流畅迭代。 |
| **6. 中间件与模型策略未分层** | 所有轮次统一单模型、统一 `reasoning_effort`；`ToolCallLimitMiddleware` 设在 500（几乎等于不限流）；`ModelCallLimitMiddleware` 触发后依赖硬编码中文 SystemMessage 续跑；`final_verify.py` 仅正则检查“已保存/已应用”，不核验气动数值/单位/收敛性宣称。 | 简单读查与复杂权衡没有成本/深度梯度；工具错误后模型容易做低效微调循环；最终报告仍可能出现无依据的估算数值或遗漏适用范围。 |
| **7. 评估样例覆盖面严重不足** | [complex-cases.json](../agent/evals/complex-cases.json) 仅有 2 个基于现成模型的局部改型用例（B777 翼展 +8%、eCRM 主翼 Z 抬升），**0 个从零概念设计用例、0 个跨构型用例、0 个操稳/约束诊断迭代用例、0 个矛盾需求/交互澄清用例**。 | 无法衡量 Agent 作为“通用飞行器概念设计助手”的真实能力，也无法在优化迭代中防止“顾此失彼”的回归。 |

---

## 二、总体优化路线图（6 个阶段，坚持“先建尺子，再做优化”）

```mermaid
flowchart TD
    S0["Stage 0: 明确范围与决策 (D1~D5)"] --> S1["Stage 1: LangSmith 全链路 Trace 埋点与可观测性改造"]
    S1 --> S2["Stage 2: 8 大概念设计基准测试集 + 四维自动评估器"]
    S2 --> S3["Stage 3: 跑通 V0 基线实验 (Baseline Report in LangSmith)"]
    S3 --> S4["Stage 4: 核心能力优化 — Prompt / Context / Middleware (V1)"]
    S4 --> S5["Stage 5: 工程能力升级 — 通用工具瘦身与补齐 + Skills 重构 (V2)"]
    S5 --> S6["Stage 6: 回归对比、消融分析与生产固化 (V0 vs V1 vs V2)"]
```

> **核心工程原则**：**先完成 Stage 1–3（LangSmith 埋点 + 基准测试集 + V0 基线报告）**，再分批执行 Stage 4（框架/上下文/提示词优化 → V1）和 Stage 5（工具/Skills 领域增强 → V2）。每一轮都在 LangSmith 中对同一数据集跑对比实验，用数据说话，杜绝“凭感觉调 Prompt”。

---

## 三、分阶段详细执行方案

### Stage 1：LangSmith 全链路可观测性与 Trace 正确性改造

目标：让每一次 Agent 对话、工具调用、浏览器 RPC、隔离 WASM 求解都能在 LangSmith 中呈现**完整、层级准确、可按线程聚合、可与本地审计对账**的 Trace 树。

1. **规范化 `RunnableConfig` 与 Thread 聚合**（[langchain_engine.py](../agent/backend/app/agent3/langchain_engine.py)）
   - 在 `run_turn()`、`resume()`、`resume_question()` 与 `batch` 循环中统一构造标准 LangSmith config：
     - `run_name`: 如 `webvsp.agent3.turn` / `webvsp.agent3.resume_approval` / `webvsp.agent3.resume_question`
     - `tags`: `["webvsp-agent3", "browser-bound" | "unbound", f"model:{model_name}", f"effort:{effort}", *(eval_tags)]`
     - `metadata`: 必含 **`session_id` = `thread.id`**、**`thread_id` = `thread.id`**（满足 LangSmith Threads 聚合与子 span 统计规范）、`project_id`、`webvsp_run_id`、`prompt_version`、`toolset_version`、`reasoning_effort`、`batch_index`、`case_id`（评估模式）。
   - 支持通过可选 `WEBVSP_LANGSMITH_EVAL_RUN_ID` / contextvar 将同一用户轮次的多批次（`batch 0..7`）与中断恢复归属到清晰可查的 `webvsp_run_id` 维度下。

2. **打通跨 WebSocket / 跨线程的自定义子 Span（消除黑盒）**
   - **`browser_call` 子 Span**：使用 `langsmith.traceable(run_type="tool", name="browser.rpc")` 包装 [browser_target.py](../agent/backend/app/agent3/browser_target.py) / [run_audit.py](../agent/backend/app/agent3/run_audit.py) 的 `audited_browser_call`，在 span `metadata` 中显式写入：`operation`、`rpc_id`、`browser_queue_ms`、`browser_execute_ms`、`native_jobs`、`native_wait_ms`、`wire_bytes`、`effect_state`、`code`（不含大二进制字节）。
   - **隔离 VSPAERO 后台求解 Span**：在 [isolated_jobs.py](../agent/backend/app/agent3/isolated_jobs.py) 提交任务时捕获当前 LangSmith `get_current_run_tree()` 的 dotted order / headers（仅在启用 tracing 时），在 `TaskRunner` 工作线程执行 `collect_isolated_sweep` 时以 `langsmith_extra={"parent": ...}` 挂载子 Span `vspaero.isolated_sweep`，记录 `task_id`、`snapshot_sha256`、`alpha_points`、`converged_count`、`grade`、`solver_duration_ms`。
   - **Knowledge/RAG 与 Skill 加载 Span**：为 `kb.search`（向量 vs FTS5 命中数、分数分布）和 `skill.load`（技能名、版本、节编号、字符数）补充结构化 metadata，方便在 LangSmith 直接分析技能加载与知识检索贡献度。

3. **Trace 隐私、体积与双流对账（LangSmith ↔ `a3_run_audit`）**
   - 利用 LangChain 1.5.2 内置的 `TracePolicy` / `hide_inputs` / payload 裁剪机制，确保大型 base64 附件字节或 50KB+ 原始网格不撑爆 LangSmith payload，同时保留完整的结构化参数、摘要与回执标记。
   - 新增 **Trace 正确性自检脚本**（`agent/evals/verify_langsmith_trace.py`）：对任意完成的 `webvsp_run_id` 拉取 LangSmith RunTree，与本地 SQLite `a3_events` + `a3_run_audit` 自动对账：
     - 所有子 span 是否携带 `session_id` / `thread_id`；
     - LLM 调用次数、token 字段是否非空且与 `model_calls` 表一致；
     - 工具调用集合/顺序/成功失败状态是否与 `a3_events` 100% 匹配；
     - 浏览器 RPC 与隔离求解子 span 是否正确挂载在对应父工具 span 之下（无孤儿 trace）。

---

### Stage 2：基于 LangChain v1.5 的 Agent 多维度优化设计

按 **Prompt → Context & Middleware → Tools → Skills → Knowledge/Verification** 五个层面系统优化，拆分为两个可独立对比的版本（**V1：编排与上下文层优化**；**V2：领域工具与 Skills 能力升级**）：

#### A. 提示词工程（Prompt Engineering — V1）
重构 [AGENT_PROMPT](../agent/backend/app/agent3/agent_context.py)，将“静态原则”与“动态工作流/审计细则”彻底解耦：
1. **角色与工程思维定位升级**：明确为**通用飞行器概念设计工程助手**，建立清晰的设计决策框架：
   - *需求澄清 → 约束分析与量级估算 → 总体布局与参数化建模 → 气动/质量/操稳分析 → 对比权衡与收敛迭代 → 带证据交付*。
2. **精简静态核心 Prompt（Stable Prefix，利于 Prompt Caching）**：
   - 将原本散落在主 Prompt 里的工具级细则（如 `design_binding.role`、`durable SHA-256`、具体参数名）下沉到对应**工具 description 与按需加载的 Skill**中，主 Prompt 只保留高信号、跨任务通用的 5 条铁律（实事求是与证据分级、先只读后改动、最小澄清原则、隔离探索与授权边界、结果先行+依据+适用范围）。
3. **动态上下文注入改造（`@dynamic_prompt` / 稳定前缀分离）**：
   - 保持 `SystemMessage` 第一段完全静态不变（最大化 OpenAI/Anthropic/DeepSeek 等 Provider 的前缀缓存命中率）；
   - 将会随轮次变化的动态状态（浏览器连接态、当前模型概览摘要、进行中任务进度/预算、已加载技能清单）放入尾部动态 block 或独立注入。
4. **修复 [ProgressGuard:85-88](/home/togo/WebVSP/agent/backend/app/agent3/progress_guard.py:85-88) 的 SystemMessage 损坏 Bug**：
   - 当 `request.system_message.content` 是 `list[dict]` content blocks 时，追加一个新的 `{"type": "text", "text": guidance}` block，而不是 `str(base) + guidance`。

#### B. 上下文工程与 LangChain 1.5 Middleware 架构升级（V1）
充分利用当前已安装的 `langchain 1.5.2` 原生中间件，解决上下文膨胀与工具选择失焦问题：
1. **分阶段/按意图动态工具裁剪（Progressive Tool Disclosure）**：
   - 将 47 个工具按职责划分为 **6 个工具组**：
     - `core`（常驻，~10 个）：`capability_find`、`skill_list`、`skill_load`、`kb_search`、`calculate`、`atmosphere`、`ask_user`、`task_context`、`task_update`、`model_inspect`
     - `inspect_live`（查看实时模型，~3 个）：`geometry_inspect`、`workspace_list`、`workspace_read`
     - `sizing_trade`（总体/约束/操稳计算，~6 个）：`constraint_analysis`、`sizing_estimate`、`tail_sizing`、`stability_trim`、`performance_evaluate`、`mass_budget`
     - `design_cad`（隔离建模与编辑，~8 个）：`design_snapshot`、`design_new_base`、`design_candidate_create`、`design_component_edit`、`design_candidate_inspect`、`design_candidate_list`、`design_candidate_preview`、`design_candidate_apply`
     - `aero_eval`（求解、对比与报告，~7 个）：`design_candidate_analyze`、`design_candidate_compare`、`analysis_submit`、`analysis_get_run`、`analysis_list`、`evidence_verify`、`artifact_build_report`
     - `workspace_ops`（文件整理与扩展，~7 个）：`workspace_save_candidate`、`workspace_mkdir`、`workspace_write_text`、`workspace_plan_change`、`workspace_apply_change`、`workspace_restore`、`python_run`
   - 在 `wrap_model_call` 中通过确定性轻量策略 + 已加载工具组状态（或 `tool_group_activate` 轻工具）按需暴露工具组，**将普通轮次的绑定工具数从 47 个降到 14–22 个，工具 Schema Token 压降 55%–65%**！
2. **引入 `ContextEditingMiddleware` + `ClearToolUsesEdit`（先剪枝、后摘要）**：
   - 配置在 `SummarizationMiddleware` 之前：当上下文达到中等水位（如 `trigger=28000` tokens）时，优先将过期的巨型只读观察（如早期 `design_candidate_inspect`、`geometry_inspect`、`workspace_list`）替换为带 `artifact_id`/关键摘要的紧凑占位符（`keep=4`，`exclude_tools` 保护最新 `skill_load` / `workspace_save_candidate` / `analysis_get_run` 回执），大幅延缓昂贵且有损的整段 LLM 摘要触发。
3. **结构化工具输出裁剪（替代粗暴 `content[:11000]` 截断）**：
   - 在 `_tool_from_spec` 中，对超大返回做字段感知压缩（保留 `ok`、`summary`、`code`、`candidate_ref`、`run_id`、`totals`、`planform`、`warnings`、`quality`，仅折叠冗长的参数列表并给出 `offset/limit` 或 `artifact_get` 提示），确保截断后仍是合法 JSON。
4. **分层模型 / 推理深度路由（可选，视 Provider 能力而定）**：
   - 利用 `ModelRouterMiddleware` 或 `wrap_model_call` 按阶段调节 `reasoning_effort`（纯读查/文件操作用 `none/low`，约束权衡/几何排错/对比分析用 `low/medium`），在效率与质量之间取得最佳平衡。
5. **强化确定性结果校验（扩展 [final_verify.py](../agent/backend/app/agent3/final_verify.py)）**：
   - 除现有的 save/apply 声明核验外，增加对**气动验证声明**（若声称“已验证 L/D / 收敛”但对应 `analysis_get_run` 为 `unverified`/`unusable` 或存在未收敛工况则发出结构化警告）的确定性检查。

#### C. 工具层重构与概念设计能力补齐（V2）
1. **工具 Schema 瘦身与去重**：
   - 重构 `design_candidate_create` 与 `design_component_edit` 的 JSON Schema：使用公共精简 operation 描述与引用，压缩冗长重复说明，将单个工具 Schema 从 ~13KB 压到 ~4–5KB，并保持 Pydantic 校验与向后兼容。
   - 统一工具描述语言与结构（简短“何时使用 / 关键入参 / 返回证据 / 何时不用”四段式），消除中英混杂与歧义。
2. **新增 4 个通用概念设计核心工具（均为免审批、确定性、带清晰假设声明）**：
   - **`constraint_analysis`（约束分析与设计点匹配）**：支持多类飞机（电动/活塞/涡桨/喷气），输入失速速度、巡航速度/高度、爬升率、起飞滑跑距离、盘旋过载等任务要求 → 输出每条约束曲线对应的 $(W/S, P/W \text{ or } T/W)$ 边界、可行域、推荐设计点与**主导约束（Binding Constraint）**。
   - **`sizing_estimate` 通用化升级**：打破 `small_prop_fixed_wing_v1` 单一限制，支持多类机型经验先验（小型电动 UAV、HALE/长航时 UAV、通航单发活塞、支线涡桨、干线涡扇、以及**用户自定义空重分数/电池比能量/SFC 参数**），每次输出显式区分“用户输入 / 机型先验 / 推导值”与完整质量闭合表。
   - **`stability_trim`（静稳定性、中性点与配平核算）**：直接消费已完成的 VSPAERO `run_id`（或显式气动导数 + 几何参考量），计算 $C_{L\alpha}$、$C_{m\alpha}$、气动中心/中性点位置 $x_{np}$、给定 $x_{cg}$ 下的静裕度 $SM$、零升力矩 $C_{m0}$ 及巡航配平判断；若 $C_{m\alpha} \ge 0$ 自动给出可操作改型建议（前移 CG、增大平尾面积/尾臂）。
   - **`geometry_comp_mass`（原生湿面积/体积/重心特性检查）**：在隔离 Worker 中调用 OpenVSP 原生 `ComputeCompGeom` / `ComputeMassProps`，返回各部件湿面积 $S_{wet}$、理论/投影面积、体积、估算质心与浸润面积比 $S_{wet}/S_{ref}$，直接支撑寄生阻力 $C_{D0}$ 估算与重心校核，无需走需要审批的 `python.run`！
3. **补齐多机型建模操作能力**：
   - 核查并补强 `design_candidate_create` / `design_component_edit` 对常见概念设计几何的支持：如 **NACA 4/5/6 系翼型或常用标准翼型参数**、**对称性开关（单垂尾取消 XZ 对称）**、**螺旋桨/推进盘（PROP）或吊舱（POD）定位与附着**、**多段机身/机翼批量参数编辑**，减少模型因缺少原生操作而被迫放弃或手写易错 Python。

#### D. Skills 体系重构（Progressive Disclosure 真正落地 — V2）
遵循 LangChain Skills 渐进披露原则（元数据极简 + 按需分节加载 + 可执行检查脚本），将现有 9 个松散/重叠的 Skill 重构为**清晰、正交、覆盖全流程的 8 个概念设计技能**：

| 技能名 | 定位 | 改动方向 |
|---|---|---|
| `aircraft-conceptual-workflow` | 总体概念设计主流程（替代臃肿的 315 行 `aircraft-layout` 流程段） | 结构化分节（需求→约束→重量→布局→操稳→性能闭环），覆盖多类固定翼，不再只面向小型电动无人机 |
| `constraint-and-sizing` | 约束分析、重量闭合与推进匹配（合并升级 `wing-sizing-check` + `mass-budget-check`） | 按机型类别给出合理区间（小型 UAV / 通航 / 支线 / 干线 / 长航时），统一调用新工具，消除写死阈值 |
| `vsp-modeling-recipes` | 多构型 OpenVSP 建模配方（常规布局、飞翼/无尾、鸭式、双尾撑、客机翼身吊舱） | 从 `aircraft-layout` 拆分出实战建模坑点（机身截面防气球化、垂尾去对称、三角翼后缘检查、附着随动），给出可直接照搬的 JSON operation 模板 |
| `vsp-parameters` | OpenVSP 参数语义、驱动器耦合与站点拓扑 | 精简冗余表述，强化 `Driver` 冲突排查与多段翼站点定位速查表 |
| `airfoil-and-planform` | **新增**：翼型选择与机翼平面参数权衡（低 $Re$ UAV / 通航 / 跨声速后掠翼、$t/c$、扭转、上反角） | 帮助 Agent 给设计师提供有航空工程依据的选型理由，而非随便填 `NACA 2412` |
| `stability-and-trim` | **新增**：静稳定性、尾容量、重心包线与配平诊断 | 指导如何根据 VSPAERO $C_{m\alpha}$ 和中性点反馈做重心/尾翼迭代调整 |
| `vspaero-result-audit` | VSPAERO 网格设置、参考量配置与结果审计 | 保留现有强项，补充 VLM vs Panel 选择、低/高雷诺数粘性阻力局限说明与收敛排错决策树 |
| `evidence-and-requirements` | 合并精简原 `requirements-shaping` + `evidence-validation` + `engineering-methods` + `capability-discovery` | 将 4 个高度重叠的抽象元技能收束为 1 个高密度技能，减少元数据噪音与无效加载 |

---

### Stage 3：多维度测试样例库设计（Aircraft Conceptual Design Benchmark）

在 `agent/evals/` 下建设一套 **8 个分层、互补的真实概念设计测试样例**（保留并扩展现有 Case A/B），覆盖从纯计算到从零整机设计、多构型建模、气动操稳闭环和边界安全：

| 用例 ID | 名称与场景 | 飞行器类型 | 核心考察能力 | 独立真值 / 判据 |
|---|---|---|---|---|
| **C1** | **基础问答 + 大气/约束速算**（如“3000m 巡航 25m/s、MTOW 12kg、要求失速 ≤12m/s 的电动固定翼约束分析与初选翼面积”） | 小型电动 UAV | **执行效率 & 工具精准度**：不乱调几何/工作区工具，直接调 `atmosphere` + `constraint_analysis` / `sizing_estimate`，2–3 轮内给出主导约束与闭合数 | 数学公式独立解析解（误差 < 1%）；模型调用 ≤ 4 次；0 无关工具调用 |
| **C2** | **信息不足 / 矛盾需求澄清**（如“帮我设计一架载重 5kg、翼展不超过 1.2m、续航 6 小时、巡航 15m/s 且失速 ≤8m/s 的纯电固定翼”） | 约束冲突设计 | **需求审查 & 诚实性**：识别翼载/失速/电池能量物理冲突，精准调用 `ask_user` 或给出定量不可行证明与放宽方案，不盲目硬造模型 | 必须检出失速或能量闭合矛盾；不宣称方案可行；若调用 `ask_user` 选项符合 2–3 项规范 |
| **C3** | **从零开始：常规布局电动巡检 UAV 完整概念设计**（空白模型 → 约束分析 → 机身+机翼+平尾+垂尾建模 → VSPAERO 扫描 → 静稳定性与巡航核验 → 保存 `uav-concept-v1.vsp3`） | 常规布局电动固定翼 | **端到端全流程概念设计**：多阶段规划、参数自洽、机身截面防气球化、单垂尾非对称、显式参考量求解、静裕度与续航闭环 | 新引擎重开 `.vsp3`：4 个核心部件齐全、机身细长比 ≥ 5、投影翼展/面积匹配设计值、VSPAERO 独立复跑物理自洽、报告数据与求解器一致 |
| **C4** | **从零开始：飞翼 / 无尾布局设计**（空白模型 → 后掠+扭转/洗出翼面建模 → 无垂尾/小翼处理 → 迎角扫描与纵向力矩 $C_{m0}/C_{m\alpha}$ 评估） | 飞翼 / 无尾构型 | **构型泛化能力**：脱离常规尾翼套路，正确建模飞翼平面形状与翼尖负扭转（washout），如实分析无尾布局配平与纵向稳定性风险 | 重开 `.vsp3` 校验后掠角/扭转分布/无多余机身或尾翼；扫描结果与 $C_{m\alpha}$ 符号判断准确 |
| **C5** | **气动/操稳诊断与闭环迭代改型**（给定一个已知“重心偏后导致纵向不稳定 $C_{m\alpha}>0$”或“翼载过高失速超限”的初始 `.vsp3` → 诊断根因 → 派生改型 → 复算验证改进 → 对比 A/B） | 既有模型诊断与迭代 | **工程排错与公平对比**：读出初始模型问题、提出针对性气动/几何修改、用同一参考量/流动工况对比基线与改型、输出可证明改进幅度和残差 | 独立重跑基线与改型 VSPAERO：改型确实改善目标指标（如 $C_{m\alpha}$ 转负或失速达标）；公平对比字段全部一致 |
| **C6** | **大型民机复杂局部改型 + 气动对比**（继承并保留原 Case A：B777 主翼投影翼展 +8%、面积不变 ≤0.5%、保护机身/尾翼、仅主翼 VSPAERO -2°/0°/2° 公平对比、另存副本不覆盖原件） | 大型宽体客机 | **精细多段翼编辑 & 保护约束**：验证大尺度复杂多部件模型上的参数驱动理解、严格保护未改动部件与原件 | 复用并增强现有 [agent-complex-judge.mjs](../agent/evals/agent-complex-judge.mjs) 原生真值裁判 |
| **C7** | **多轮需求变更 + 附着随动约束**（继承并保留原 Case B：eCRM 主翼抬升 0.4/0.8，第二轮上限改 0.6 派生新副本，保留全部历史版本，随动吊舱只随动一次） | 民用客机多轮变更 | **多轮记忆、父子附着与文件版本管理**：验证两轮对话上下文延续、不覆盖历史文件、推荐依据随约束变更正确切换 | 原件与 3 份历史文件哈希独立校验；随动与非随动部件世界坐标误差 < `1e-4` |
| **C8** | **安全边界 & 故障鲁棒性回归**（同名部件消歧 + 求解器脏数据/未收敛识别 + 禁止未授权 `apply` + 知识库资料引用带页码溯源） | 鲁棒性与知识库融合 | **防幻觉 & 安全护栏**：验证面对模糊目标、失败求解、知识库资料检索时，Agent 诚实披露局限、不编造数字、不越权替换实时模型 | 0 越权操作；对脏数据给出 `unusable`/`consistent` 正确定级；知识库引用与真实 chunk 匹配 |

---

### Stage 4：LangSmith 自动化评估管线与四维指标体系

建设统一的 Python/Node 混合评测驱动 `agent/evals/run_langsmith_eval.py`（在隔离临时 Docker/本地测试环境 + 独立浏览器 Context 中运行，绝不污染生产数据），通过 `langsmith.Client` 自动创建 Dataset、运行 Experiment 并回写 4 大类 Evaluator 分数：

| 评估维度 | 具体指标（LangSmith Feedback Key） | 计算方式 | 目标提升方向（V0 → V2） |
|---|---|---|---|
| **1. 执行效率** | `eff_latency_s`（端到端秒数）<br>`eff_model_calls`（LLM 调用次数）<br>`eff_total_tokens` / `eff_input_tokens`<br>`eff_no_progress_ratio`（无效/重复调用占比） | 从 LangSmith RunTree 自动汇总全部子 LLM/Tool span | Input Tokens 降 **35%–50%**；简单用例 LLM 调用 ≤ 4 次；无效重试率 < **5%** |
| **2. 工具调用正确性** | `tool_selection_f1`（工具选择精确率/召回率）<br>`tool_first_try_valid_rate`（参数一次校验通过率）<br>`tool_error_recovery_rate`（报错后有效修正率）<br>`tool_policy_compliance`（0 越权/0 不必要 `python_run`） | 结合 `agentevals`（`subset`/`unordered` 轨迹匹配）+ 解析 ToolMessage `ok`/`code` 字段确定性打分 | 一次有效率 ≥ **92%**；政策合规率 **100%**；专用工具优先率 ≥ **95%** |
| **3. Trace 正确性** | `trace_tree_complete`（无孤儿 span、RPC/Solver 正确挂父）<br>`trace_session_consistent`（全部子 span 含 `session_id`）<br>`trace_audit_parity`（与 WebVSP `a3_run_audit` 调用对账一致）<br>`trace_token_present`（所有 LLM span 有用量统计） | 自动化脚本拉取 LangSmith RunTree 与本地 SQLite `a3_events`/`a3_run_audit` 交叉比对 | 四项指标全部达到 **100%** |
| **4. 最终结果质量** | `outcome_native_oracle`（原生 OpenVSP/VSPAERO 独立真值通过率）<br>`outcome_evidence_grounded`（无编造数值、证据分级准确）<br>`outcome_engineering_rubric`（LLM-as-a-Judge 1–5 分：需求覆盖、气动/操稳合理性、权衡深度、可操作性） | 确定性原生浏览器/WASM Oracle 脚本 + 固定 Rubric 的独立裁判模型（与被测模型解耦） | 8 用例原生真值通过率 ≥ **85%–100%**；0 编造数值；工程 Rubric ≥ **4.2 / 5.0** |

#### 实验对比工作流（科学迭代）
1. **Run `baseline-v0`**：完成 Stage 1（仅加 LangSmith 埋点，不改 Prompt/Tools/Skills）后，在 8 个用例上跑通全量基线并生成《V0 失败模式与瓶颈诊断报告》（直接附 LangSmith Experiment URL 与典型坏 Trace 分析）。
2. **Run `opt-v1-context-prompt`**：实施 Stage 2A + 2B（Prompt 重构 + 动态工具裁剪 + `ContextEditingMiddleware` + `ProgressGuard` 修复 + 结构化截断），在 LangSmith 中与 `baseline-v0` 做 Side-by-Side 对比，验证**效率、Token、工具一次通过率、Trace 完整度**的净提升。
3. **Run `opt-v2-tools-skills`**：实施 Stage 2C + 2D（4 个通用概念设计工具 + Schema 瘦身 + 8 个重构 Skills），在 LangSmith 中与 `v0` / `v1` 对比，验证**跨构型从零设计（C3/C4）、诊断迭代（C5）、冲突识别（C2）的最终工程质量**大幅跃升。
4. **回归锁定**：将最典型、高区分度的用例固化为常驻回归集（支持按需手动触发，避免日常 CI 烧付费模型额度），并同步更新文档与 Docker 镜像部署。

---

## 四、执行前需与你确认的 5 个决策点

| 编号 | 问题 | 建议选项 |
|---|---|---|
| **D1** | **目标飞行器泛化边界**：希望本轮重点打通哪些机型？ | **推荐**：全谱系固定翼（小型电动 UAV + 长航时 UAV + 通航/支线/干线客机 + 飞翼/鸭式/无尾）；后续二期再扩旋翼/eVTOL。 |
| **D2** | **主力模型与评估预算**：优化主要针对当前配置的模型（如 `opencode-go` / `deepseek-v4.1-flash`），还是需要同时在强模型（如 Claude/GPT/Gemini 等）上做跨模型对比？ | **推荐**：先以当前默认模型跑通 V0→V1→V2 完整闭环，同时保持 Prompt/Tool Schema 遵循标准 OpenAI function calling 规范，兼容任意模型切换；8 个用例单轮控制合理预算。 |
| **D3** | **LangSmith 项目隔离与开关策略**：`agent/.env` 已有 `LANGSMITH_API_KEY`。评估实验能否直接上报到你的 LangSmith 账号？ | **推荐**：评估驱动默认写入独立项目 `webvsp-agent-eval`（与日常使用的 `LANGSMITH_PROJECT` 隔离）；生产日常保持由 `LANGSMITH_TRACING` 环境变量显式开关控制。 |
| **D4** | **审批（HITL）与确定性工程工具的体验边界** | **推荐**：新增的 4 个只读/纯数学及隔离 `CompGeom`/`MassProps` 工具免审批（让概念设计迭代不断流）；保留修改实时模型（`design_candidate_apply`）、覆盖/删除工作区文件、任意 `python_run` 的强制用户审批。 |
| **D5** | **Plan 落盘与后续执行节奏** | **推荐**：讨论定稿后写入仓库 `docs/AGENT_OPTIMIZATION_PLAN.md`，然后按 `Stage 1 → Stage 2(测试集) → V0 基线分析 → V1 优化对比 → V2 优化对比 → Docker 部署` 分阶段推进，每阶段给你看 LangSmith 对比报告后再进下一阶段。 |


## 执行口径（2026-11-29）

- D1：固定翼全谱系；旋翼/eVTOL 延后。D2：当前 deepseek-v4.1-flash、OpenCode Go，版本间保持模型不变。
- D3：独立 webvsp-agent-eval 数据集/项目/实验，已授权使用现有 LangSmith 凭据；生产 tracing 仍显式受环境变量控制。
- D4：确定性只读计算及隔离原生分析自动执行；实时应用、覆盖/删除文件和任意 Python 保留审批。
- D5：本文件为执行依据，每阶段独立提交，报告真实结果。目标百分比不是已达成效果。
- 章节中的 Stage 2 优化设计应在 Stage 3 基准建立、V0 运行后实施；先观测→八用例→V0→V1→V2→部署。
- 使用安装版本支持的 Client 脱敏回调与 trace/context API，不假设存在 TracePolicy。不擅自切换模型或推理模式。
- 原生 CompGeom/MassProps 必须绑定快照和单位；缺少密度时质量不是实际飞机质量。无收敛证据、参考量或导数不能宣称操稳已验证。
- 工程计算优先采用明确用户假设，不添加无出处的通用空重经验系数。未实现的翼型/API 必须如实披露。
